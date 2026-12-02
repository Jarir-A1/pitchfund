"""Background job handlers (imported lazily by app.worker.runner._load_handlers).

ingest_submission  extract -> sanitise -> chunk -> embed one proposal version (IR 3.7.1, NFR7)
judge_run          score every (submission, criterion) task of one AI Judge run
                   (IR 3.7.4, FR22-FR24, NFR14) - the logic lives in app.services.judge
coach_request      answer one Pitch Coach request (FR9-FR12) - app.services.coach; it runs
                   as the student who asked, not in the system context
embed_chunks       vectors for chunks the API stored without them (only the worker loads the
                   embedding model, so the API stays small)

Handlers run in a SYSTEM security context limited to the job's tenant
(`job.system_context()`): staff rights inside one lecturer's data, nothing else (NFR1).
They are idempotent: a job picked up again after a crash finds the work already stored
and finishes without repeating it.
"""

from __future__ import annotations

import logging
import uuid

from app.core import events
from app.core.errors import AppError
from app.core.storage import get_storage
from app.db.enums import JobKind, ProcessingStatus
from app.db.models import Submission
from app.db.session import tenant_session
from app.rag.ingest import embed_missing_chunks, ingest_proposal
from app.services import auth as _auth  # noqa: F401 - see below
from app.services import coach as coach_service
from app.services.judge import execute_run, fail_run_of_job
from app.worker.queue import JobContext, JobInfo, JobOutcome, handler, on_failure

log = logging.getLogger("pitchfund.worker.handlers")

# Importing services.auth applies its TeamMember.user mapper fix (a known bug in the shared
# models.py). The API imports it via main.py; a standalone worker (`python -m app.worker`)
# only imports this module, so without the import every ORM query here would fail.


@handler(JobKind.INGEST_SUBMISSION)
async def ingest_submission(job: JobInfo, ctx: JobContext) -> JobOutcome:
    submission_id = uuid.UUID(str(job.payload["submission_id"]))

    # 1. Short read: what to process (and whether it is already done).
    async with tenant_session(job.system_context()) as session:
        submission = await session.get(Submission, submission_id)
        if submission is None:
            return JobOutcome.done("The submission no longer exists.")
        if submission.proposal_status == ProcessingStatus.READY:
            return JobOutcome.done("Already processed.")
        key, filename, mime = submission.proposal_storage_key, submission.proposal_filename, submission.proposal_mime
    if not key:
        return JobOutcome.fail("This submission version has no proposal file.")

    # 2. Read the stored original outside any transaction (storage may be remote, e.g. S3).
    data: bytes | None
    try:
        data = await get_storage().get(key)
    except AppError as exc:
        if exc.code != "FILE_NOT_FOUND":
            raise
        data = None  # permanent: retrying cannot bring the file back

    # 3. Process and store in one transaction, locking the row so two workers cannot both
    #    write the same version.
    async with tenant_session(job.system_context()) as session:
        submission = await session.get(Submission, submission_id, with_for_update=True)
        if submission is None:
            return JobOutcome.done("The submission no longer exists.")
        if submission.proposal_status == ProcessingStatus.READY:
            return JobOutcome.done("Already processed.")
        if data is None:
            submission.proposal_status = ProcessingStatus.FAILED.value
            submission.proposal_error = "The uploaded file could not be found. Upload it again."
        else:
            await ingest_proposal(session, submission, data, filename or "proposal", mime)
        await events.publish(
            session,
            submission.campaign_id,
            "submission",
            {"team_id": str(submission.team_id), "submission_id": str(submission.id), "status": submission.proposal_status},
        )
        status, words = submission.proposal_status, submission.proposal_word_count
    log.info("submission %s processed: %s (%s words)", submission_id, status, words)
    return JobOutcome.done(f"Proposal {status}.", progress={"status": status, "word_count": words})


@handler(JobKind.JUDGE_RUN)
async def judge_run(job: JobInfo, ctx: JobContext) -> JobOutcome:
    """Resumable: tasks already stored for the run are skipped, so a job picked up again
    after a provider outage or a crash only scores what is missing (NFR14)."""
    return await execute_run(job)


@on_failure(JobKind.JUDGE_RUN)
async def judge_run_failed(job: JobInfo, message: str) -> None:
    """The job failed for good (crashed on every attempt, waited longer than the wait
    budget, or has no handler): the run must not stay queued, scoring or "waiting for the
    AI provider" for ever, where it would block new runs and publishing."""
    await fail_run_of_job(job, message)


@handler(JobKind.EMBED_CHUNKS)
async def embed_chunks(job: JobInfo, ctx: JobContext) -> JobOutcome:
    """Vectors for chunks the API stored without them (rubric, brief, evaluation variants):
    only the worker loads the embedding model. Idempotent: done chunks are not redone."""
    source_id = uuid.UUID(str(job.payload["source_id"]))
    async with tenant_session(job.system_context()) as session:
        count = await embed_missing_chunks(session, [source_id])
    return JobOutcome.done(f"{count} chunks embedded.")


@handler(JobKind.COACH_REQUEST)
async def coach_request(job: JobInfo, ctx: JobContext) -> JobOutcome:
    """One Pitch Coach request (check my draft / ask): the model call, the output filter
    and the stored answer. The logic lives in app.services.coach.run_request."""
    return await coach_service.run_request(job)


@on_failure(JobKind.COACH_REQUEST)
async def coach_request_failed(job: JobInfo, message: str) -> None:
    await coach_service.request_failed(job, message)


__all__ = ["coach_request", "coach_request_failed", "embed_chunks", "ingest_submission", "judge_run", "judge_run_failed"]


@on_failure(JobKind.INGEST_SUBMISSION)
async def ingest_submission_failed(job: JobInfo, message: str) -> None:
    """After the last attempt, show the team a clear 'failed' state instead of an
    upload that stays 'processing' for ever."""
    submission_id = job.payload.get("submission_id")
    if not submission_id:
        return
    async with tenant_session(job.system_context()) as session:
        submission = await session.get(Submission, uuid.UUID(str(submission_id)))
        if submission is None or submission.proposal_status != ProcessingStatus.PROCESSING.value:
            return
        submission.proposal_status = ProcessingStatus.FAILED.value
        submission.proposal_error = "We could not process this file. Please upload it again or try a different format."
        await events.publish(
            session, submission.campaign_id, "submission",
            {"team_id": str(submission.team_id), "submission_id": str(submission.id), "status": "failed"},
        )
