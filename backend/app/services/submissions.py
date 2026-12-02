"""Team submissions: proposal, slides and pitch video, with full version history (FR7, FR8).

Versioning model: a submission row is a SNAPSHOT of all three slots. Every change (new
proposal, new slides, new video link, or removing one of them) creates a new version that
copies the unchanged slots from the previous current version, and exactly one version is
current (partial unique index). So the history shows precisely what the team had
submitted at any moment, and the Judge always reads one consistent version.

Only the proposal is read by the AI (IR 3.7.1): it is extracted, sanitised and indexed in
the background (JobKind.INGEST_SUBMISSION) because a long PDF can take seconds to process.
Slides and video are stored for the lecturer and investors, never indexed.

Uploads are allowed for team members while the campaign is open or funding (FR7); a
database trigger refuses inserts in any other state even if this check were bypassed.
"""

from __future__ import annotations

import hashlib
import io
import uuid
import zipfile
from pathlib import PurePath
from urllib.parse import urlsplit

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import func, select

from app.config import settings
from app.core import audit, events
from app.core.context import Scope
from app.core.errors import AppError, Conflict
from app.core.storage import INCOMING_PREFIX, get_storage, make_key
from app.core.uploads import UploadedFile
from app.db.enums import JobKind, ProcessingStatus
from app.db.models import Campaign, Submission, Team, User
from app.rag.extract import KIND_DOCX, KIND_PDF, MIME_BY_KIND, detect_kind
from app.rag.ingest import advisory_lock, copy_proposal_chunks
from app.schemas.submissions import (
    DirectUploadTicket,
    ProposalSlot,
    SanitisationSummary,
    SlidesSlot,
    SubmissionVersion,
    SubmissionView,
    UploadLimits,
    VideoSlot,
)
from app.services.access import (
    UPLOAD_STATES,
    load_campaign,
    require_status,
    require_team_member,
    require_team_member_or_lecturer,
)
from app.worker.queue import enqueue

PROPOSAL_EXTS = (".pdf", ".docx")
SLIDES_EXTS = (".pdf", ".ppt", ".pptx")
SLOTS = ("proposal", "slides", "video")
SLOT_LABEL = {"proposal": "proposal", "slides": "slides", "video": "video link"}
MAX_FILENAME = 200
INGEST_MAX_ATTEMPTS = 5

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
SLIDES_MIME = {
    ".pdf": "application/pdf",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
}
_VIDEO_HOSTS = (
    ("youtube", ("youtube.com", "youtu.be", "youtube-nocookie.com")),
    ("vimeo", ("vimeo.com",)),
    ("drive", ("drive.google.com", "docs.google.com")),
    ("onedrive", ("onedrive.live.com", "1drv.ms", "sharepoint.com")),
)


# =============================================================================
# Upload validation (shared with the rubric and brief uploads)
# =============================================================================
def _file_error(code: str, message: str, status: int = 422) -> AppError:
    return AppError(message, code=code, field="file", status_code=status)


def clean_filename(raw: str | None) -> str:
    """The original name, for display only (storage keys never use it). Path parts and
    control characters are dropped so it is safe to show and to put in a header."""
    name = PurePath((raw or "").replace("\\", "/")).name
    name = "".join(ch for ch in name if ch.isprintable() and ch not in '"\r\n')
    name = name.strip() or "upload"
    if len(name) > MAX_FILENAME:
        stem, suffix = PurePath(name).stem, PurePath(name).suffix[:12]
        name = stem[: MAX_FILENAME - len(suffix)] + suffix
    return name


def _ext_list(exts: tuple[str, ...]) -> str:
    return ", ".join(exts[:-1]) + f" or {exts[-1]}" if len(exts) > 1 else exts[0]


def checked_name(raw: str | None, *, allowed: tuple[str, ...], what: str) -> str:
    """The cleaned filename, if its extension is one of `allowed`."""
    filename = clean_filename(raw)
    if PurePath(filename.lower()).suffix not in allowed:
        raise _file_error(
            "UNSUPPORTED_FILE_TYPE", f"Upload the {what} as a {_ext_list(allowed)} file. '{filename}' is not one of these."
        )
    return filename


async def read_upload(file: UploadedFile, *, max_mb: int, allowed: tuple[str, ...], what: str) -> tuple[bytes, str, str | None]:
    """Read an upload with a hard size limit. Returns (data, clean filename, client MIME).

    The extension is checked first (cheap, clear message); the CONTENT is checked against
    it afterwards (magic bytes), so a renamed file is refused too."""
    filename = checked_name(file.filename, allowed=allowed, what=what)
    limit = max_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise _file_error("FILE_TOO_LARGE", f"The {what} must be {max_mb} MB or smaller.", status=413)
    if not data:
        raise _file_error("FILE_EMPTY", f"'{filename}' is empty. Choose the file again and re-upload it.")
    return data, filename, file.content_type


def _zip_has(data: bytes, member: str) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return member in archive.namelist()
    except zipfile.BadZipFile:
        return False


def check_proposal(data: bytes, filename: str, mime: str | None) -> str:
    """Magic-byte check for a proposal (.pdf/.docx). Returns the MIME type to store."""
    kind = detect_kind(data, filename, mime)  # friendly errors for renamed/legacy/corrupt files
    if kind not in (KIND_PDF, KIND_DOCX):
        raise _file_error("UNSUPPORTED_FILE_TYPE", "Upload the proposal as a PDF or a Word document (.docx).")
    if kind == KIND_DOCX and not _zip_has(data, "word/document.xml"):
        raise _file_error(
            "FILE_TYPE_MISMATCH", f"'{filename}' is named like a Word document, but it is not one. Save it again as .docx."
        )
    return MIME_BY_KIND[kind]


def check_slides(data: bytes, filename: str) -> str:
    """Magic-byte check for slides (.pdf/.ppt/.pptx). Returns the MIME type to store."""
    ext = PurePath(filename.lower()).suffix
    ok = {
        ".pdf": _PDF_MAGIC in data[:1024],
        ".pptx": data.startswith(_ZIP_MAGIC) and _zip_has(data, "ppt/presentation.xml"),
        ".ppt": data.startswith(_OLE_MAGIC),
    }.get(ext, False)
    if not ok:
        raise _file_error(
            "FILE_TYPE_MISMATCH",
            f"'{filename}' is named like a {ext.lstrip('.').upper()} file, but its contents are not. "
            "Export the slides again in that format and re-upload them.",
        )
    return SLIDES_MIME[ext]


def validate_video_url(raw: str) -> tuple[str, str]:
    """(url, provider). Only https links: an http or javascript: link shown to investors
    would be a security risk, and every major video host serves https."""
    url = raw.strip()
    parts = urlsplit(url)
    if parts.scheme.lower() != "https" or not parts.hostname or any(ch.isspace() for ch in url):
        raise AppError(
            "Paste the full video link starting with https:// (for example from YouTube, Vimeo or Google Drive).",
            code="VIDEO_URL_INVALID",
            field="url",
            status_code=422,
        )
    if parts.username or parts.password:
        raise AppError("Video links must not contain a username or password.", code="VIDEO_URL_INVALID", field="url", status_code=422)
    return url, video_provider(url)


def video_provider(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    for provider, domains in _VIDEO_HOSTS:
        if any(host == d or host.endswith("." + d) for d in domains):
            return provider
    return "link"


# =============================================================================
# Versions
# =============================================================================
async def current_submission(s: Scope, team_id: uuid.UUID) -> Submission | None:
    row = await s.session.execute(select(Submission).where(Submission.team_id == team_id, Submission.is_current.is_(True)))
    return row.scalars().first()


def _copy_proposal(source: Submission, target: Submission) -> None:
    for name in (
        "proposal_filename", "proposal_storage_key", "proposal_mime", "proposal_size", "proposal_sha256",
        "proposal_text", "proposal_word_count", "proposal_status", "proposal_error", "sanitisation",
    ):
        setattr(target, name, getattr(source, name))


def _copy_slides(source: Submission, target: Submission) -> None:
    for name in ("slides_filename", "slides_storage_key", "slides_mime", "slides_size"):
        setattr(target, name, getattr(source, name))


async def _new_version(
    s: Scope, team: Team, campaign: Campaign, *, keep: set[str], summary: str
) -> tuple[Submission, Submission | None]:
    """Create the next version, copying the slots in `keep` from the current one.
    Returns (new version, previous current version or None)."""
    await advisory_lock(s.session, f"submission:{team.id}")
    previous = await current_submission(s, team.id)  # read AFTER the lock: no lost updates
    version = int(await s.session.scalar(select(func.max(Submission.version_no)).where(Submission.team_id == team.id)) or 0)
    if previous is not None:
        previous.is_current = False
        await s.session.flush()  # free the "one current version" slot before inserting
    new = Submission(
        team_id=team.id,
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        version_no=version + 1,
        is_current=True,
        change_summary=summary[:200],
        submitted_by=s.user.id,
        proposal_status=ProcessingStatus.NONE.value,
        sanitisation={},
    )
    if previous is not None:
        if "proposal" in keep:
            _copy_proposal(previous, new)
        if "slides" in keep:
            _copy_slides(previous, new)
        if "video" in keep:
            new.video_url = previous.video_url
    s.session.add(new)
    await s.session.flush()
    if previous is not None and "proposal" in keep:
        await _carry_proposal_index(s, campaign, previous, new)
    return new, previous


async def _carry_proposal_index(s: Scope, campaign: Campaign, previous: Submission, new: Submission) -> None:
    """An unchanged proposal keeps its index: copy the chunks if it is ready, or process the
    new version too if the previous one is still being processed."""
    if previous.proposal_status == ProcessingStatus.READY:
        await copy_proposal_chunks(s.session, previous.id, new.id)
    elif previous.proposal_status == ProcessingStatus.PROCESSING:
        await _enqueue_ingest(s, campaign, new)


async def _enqueue_ingest(s: Scope, campaign: Campaign, submission: Submission) -> None:
    await enqueue(
        s.session,
        JobKind.INGEST_SUBMISSION,
        {"submission_id": submission.id},
        campaign_id=campaign.id,
        owner_lecturer_id=campaign.owner_lecturer_id,
        max_attempts=INGEST_MAX_ATTEMPTS,
    )


async def _load_for_upload(s: Scope, team_id: uuid.UUID) -> tuple[Team, Campaign]:
    team = await require_team_member(s, team_id)
    campaign = await load_campaign(s, team.campaign_id)
    require_status(campaign, UPLOAD_STATES, "change your submission")
    return team, campaign


async def _record(s: Scope, campaign: Campaign, team: Team, new: Submission, action: str, payload: dict[str, object]) -> None:
    await audit.record(
        s.session,
        s.ctx,
        action,
        owner_lecturer_id=campaign.owner_lecturer_id,
        campaign_id=campaign.id,
        entity_type="submission",
        entity_id=new.id,
        payload={"team_id": team.id, "version_no": new.version_no, **payload},
        ip=s.ip,
    )
    # Live update: the team's room and the lecturer's dashboard refresh on their next pulse
    # (FR6: the team's own members and the lecturer only).
    await events.publish(
        s.session,
        campaign.id,
        "submission",
        {"team_id": str(team.id), "submission_id": str(new.id), "status": new.proposal_status},
    )


# =============================================================================
# Commands
# =============================================================================
async def upload_proposal(s: Scope, team_id: uuid.UUID, file: UploadedFile) -> SubmissionVersion:
    team, campaign = await _load_for_upload(s, team_id)
    data, filename, client_mime = await read_upload(
        file, max_mb=settings.max_upload_mb_proposal, allowed=PROPOSAL_EXTS, what="proposal"
    )
    mime = check_proposal(data, filename, client_mime)
    key = make_key("submissions", campaign.id, team.id, filename=filename)
    await get_storage().put(key, data, mime)
    return await _save_proposal(s, team, campaign, data, filename, mime, key)


async def _save_proposal(
    s: Scope, team: Team, campaign: Campaign, data: bytes, filename: str, mime: str, key: str
) -> SubmissionVersion:
    """A checked proposal, already in storage at `key`, becomes the new current version."""
    new, _ = await _new_version(s, team, campaign, keep={"slides", "video"}, summary=f"New proposal: {filename}")
    sha256 = hashlib.sha256(data).hexdigest()
    new.proposal_filename = filename
    new.proposal_storage_key = key
    new.proposal_mime = mime
    new.proposal_size = len(data)
    new.proposal_sha256 = sha256
    new.proposal_status = ProcessingStatus.PROCESSING.value
    await s.session.flush()
    await _enqueue_ingest(s, campaign, new)
    await _record(
        s, campaign, team, new, "submission.uploaded",
        {"slot": "proposal", "filename": filename, "size": len(data), "sha256": sha256},
    )
    await s.session.flush()
    return await version_out(s, new, lecturer=False)


async def upload_slides(s: Scope, team_id: uuid.UUID, file: UploadedFile) -> SubmissionVersion:
    team, campaign = await _load_for_upload(s, team_id)
    data, filename, _ = await read_upload(file, max_mb=settings.max_upload_mb_slides, allowed=SLIDES_EXTS, what="slides")
    mime = check_slides(data, filename)
    key = make_key("submissions", campaign.id, team.id, filename=filename)
    await get_storage().put(key, data, mime)
    return await _save_slides(s, team, campaign, data, filename, mime, key)


async def _save_slides(
    s: Scope, team: Team, campaign: Campaign, data: bytes, filename: str, mime: str, key: str
) -> SubmissionVersion:
    """Checked slides, already in storage at `key`, become the new current version."""
    new, _ = await _new_version(s, team, campaign, keep={"proposal", "video"}, summary=f"New slides: {filename}")
    new.slides_filename = filename
    new.slides_storage_key = key
    new.slides_mime = mime
    new.slides_size = len(data)
    await _record(s, campaign, team, new, "submission.uploaded", {"slot": "slides", "filename": filename, "size": len(data)})
    await s.session.flush()
    return await version_out(s, new, lecturer=False)


# =============================================================================
# Direct uploads to S3 (decision D10): ticket -> browser uploads -> complete
# =============================================================================
DIRECT_UPLOAD_EXPIRES_S = 900       # the upload form is valid for 15 minutes (big slides, slow Wi-Fi)
DIRECT_TOKEN_MAX_AGE_S = 3600       # ... and the file must be confirmed within an hour
_DIRECT_SALT = "pitchfund-direct-upload-v1"


def _slot_rules(slot: str) -> tuple[tuple[str, ...], int, str]:
    """(allowed extensions, limit in bytes, what to call it) for a file slot."""
    if slot == "proposal":
        return PROPOSAL_EXTS, settings.max_upload_mb_proposal * 1024 * 1024, "proposal"
    return SLIDES_EXTS, settings.max_upload_mb_slides * 1024 * 1024, "slides"


def _signer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(settings.secret_key, salt=_DIRECT_SALT)


async def direct_upload_ticket(s: Scope, team_id: uuid.UUID, slot: str, filename: str, size: int) -> DirectUploadTicket:
    """Step 1. The same checks as an ordinary upload, BEFORE any byte is sent: a member of
    the team, the campaign open or funding, an allowed file type, within the size limit."""
    team, campaign = await _load_for_upload(s, team_id)
    allowed, limit, what = _slot_rules(slot)
    name = checked_name(filename, allowed=allowed, what=what)
    if size > limit:
        raise _file_error("FILE_TOO_LARGE", f"The {what} must be {limit // (1024 * 1024)} MB or smaller.", status=413)
    if size <= 0:
        raise _file_error("FILE_EMPTY", f"'{name}' is empty. Choose the file again and re-upload it.")
    storage = get_storage()
    if not storage.direct_uploads:
        return DirectUploadTicket(direct=False, url=None, fields={}, token=None, max_bytes=limit, expires_in=0)
    key = make_key(INCOMING_PREFIX, campaign.id, team.id, filename=name)
    url, fields = await storage.presigned_post(key, max_bytes=limit, expires_s=DIRECT_UPLOAD_EXPIRES_S)
    token = _signer().dumps({"key": key, "team": str(team.id), "slot": slot, "user": str(s.user.id), "name": name})
    return DirectUploadTicket(
        direct=True, url=url, fields=fields, token=token, max_bytes=limit, expires_in=DIRECT_UPLOAD_EXPIRES_S
    )


def _read_token(token: str, *, team_id: uuid.UUID, slot: str, user_id: uuid.UUID) -> tuple[str, str]:
    """(storage key, filename) from a ticket token, if it was issued to this user, for this
    team and slot, within the last hour. The key can only be one the server made."""
    try:
        data = _signer().loads(token, max_age=DIRECT_TOKEN_MAX_AGE_S)
    except SignatureExpired as exc:
        raise _file_error("UPLOAD_EXPIRED", "This upload took too long and has expired. Choose the file again.", 410) from exc
    except BadSignature as exc:
        raise _file_error("UPLOAD_INVALID", "This upload could not be confirmed. Choose the file again.", 400) from exc
    if (data.get("team"), data.get("slot"), data.get("user")) != (str(team_id), slot, str(user_id)):
        raise _file_error("UPLOAD_INVALID", "This upload belongs to another team, slot or person.", 403)
    key, name = str(data.get("key") or ""), str(data.get("name") or "upload")
    if not key.startswith(f"{INCOMING_PREFIX}/"):
        raise _file_error("UPLOAD_INVALID", "This upload could not be confirmed. Choose the file again.", 400)
    return key, name


async def complete_direct_upload(s: Scope, team_id: uuid.UUID, slot: str, token: str) -> SubmissionVersion:
    """Step 3. The file is in storage: check its real size and contents (magic bytes, as for
    an ordinary upload), copy it to its permanent key and save the new version. A file that
    fails a check is deleted at once."""
    team, campaign = await _load_for_upload(s, team_id)
    incoming, name = _read_token(token, team_id=team.id, slot=slot, user_id=s.user.id)
    _, limit, what = _slot_rules(slot)
    storage = get_storage()
    size = await storage.size(incoming)
    if size is None:
        raise Conflict(f"The {what} did not arrive in storage. Choose the file again.", code="UPLOAD_MISSING")
    try:
        if size > limit:
            raise _file_error("FILE_TOO_LARGE", f"The {what} must be {limit // (1024 * 1024)} MB or smaller.", status=413)
        data = await storage.get(incoming)
        mime = check_proposal(data, name, None) if slot == "proposal" else check_slides(data, name)
    except AppError:
        await storage.delete(incoming)
        raise
    key = make_key("submissions", campaign.id, team.id, filename=name)
    await storage.copy(incoming, key, mime)
    await storage.delete(incoming)
    if slot == "proposal":
        return await _save_proposal(s, team, campaign, data, name, mime, key)
    return await _save_slides(s, team, campaign, data, name, mime, key)


async def set_video(s: Scope, team_id: uuid.UUID, url: str) -> SubmissionVersion:
    team, campaign = await _load_for_upload(s, team_id)
    clean, provider = validate_video_url(url)
    current = await current_submission(s, team.id)
    if current is not None and current.video_url == clean:
        return await version_out(s, current, lecturer=False)  # no change, no new version
    new, _ = await _new_version(s, team, campaign, keep={"proposal", "slides"}, summary="Video link updated")
    new.video_url = clean
    await _record(s, campaign, team, new, "submission.uploaded", {"slot": "video", "url": clean, "provider": provider})
    await s.session.flush()
    return await version_out(s, new, lecturer=False)


def _has_slot(submission: Submission | None, slot: str) -> bool:
    if submission is None:
        return False
    return bool(
        {"proposal": submission.proposal_storage_key, "slides": submission.slides_storage_key, "video": submission.video_url}[slot]
    )


async def clear_slot(s: Scope, team_id: uuid.UUID, slot: str) -> SubmissionVersion:
    """Remove one slot by creating a version without it (history keeps the old file)."""
    team, campaign = await _load_for_upload(s, team_id)
    if not _has_slot(await current_submission(s, team.id), slot):
        raise Conflict(f"There is no {SLOT_LABEL[slot]} to remove.", code="NOTHING_TO_REMOVE")
    keep = set(SLOTS) - {slot}
    new, _ = await _new_version(s, team, campaign, keep=keep, summary=f"Removed the {SLOT_LABEL[slot]}")
    await _record(s, campaign, team, new, "submission.cleared", {"slot": slot})
    await s.session.flush()
    return await version_out(s, new, lecturer=False)


# =============================================================================
# Queries
# =============================================================================
def _sanitisation(submission: Submission, *, lecturer: bool) -> SanitisationSummary | None:
    record = submission.sanitisation or {}
    if submission.proposal_status != ProcessingStatus.READY or not record:
        return None
    spans = list(record.get("injection_spans") or [])
    return SanitisationSummary(
        hidden_text_removed=int(record.get("hidden_text_removed") or 0),
        instruction_like_removed=len(spans),
        flags=list(record.get("flags") or []),
        hidden_samples=list(record.get("hidden_samples") or []) if lecturer else None,
        injection_spans=spans if lecturer else None,
    )


def build_version(submission: Submission, submitted_by_name: str | None, *, lecturer: bool) -> SubmissionVersion:
    base = f"/api/files/submission/{submission.id}"
    proposal = (
        ProposalSlot(
            filename=submission.proposal_filename or "proposal",
            status=submission.proposal_status,
            word_count=submission.proposal_word_count,
            error=submission.proposal_error,
            size=submission.proposal_size,
            download_url=f"{base}/proposal",
        )
        if submission.proposal_storage_key
        else None
    )
    slides = (
        SlidesSlot(filename=submission.slides_filename or "slides", size=submission.slides_size, download_url=f"{base}/slides")
        if submission.slides_storage_key
        else None
    )
    video = VideoSlot(url=submission.video_url, provider=video_provider(submission.video_url)) if submission.video_url else None
    return SubmissionVersion(
        id=submission.id,
        version_no=submission.version_no,
        is_current=submission.is_current,
        change_summary=submission.change_summary,
        submitted_by=submission.submitted_by,
        submitted_by_name=submitted_by_name,
        submitted_at=submission.submitted_at,
        proposal=proposal,
        slides=slides,
        video=video,
        sanitisation=_sanitisation(submission, lecturer=lecturer),
    )


async def version_out(s: Scope, submission: Submission, *, lecturer: bool) -> SubmissionVersion:
    await s.session.refresh(submission)  # server defaults (submitted_at)
    name = await s.session.scalar(select(User.full_name).where(User.id == submission.submitted_by)) if submission.submitted_by else None
    return build_version(submission, name, lecturer=lecturer)


async def submission_view(s: Scope, team_id: uuid.UUID) -> SubmissionView:
    """Current version + history, for the team's members and the owning lecturer."""
    team = await require_team_member_or_lecturer(s, team_id)
    campaign = await load_campaign(s, team.campaign_id)
    lecturer = s.user.role == "lecturer"
    rows = await s.session.execute(
        select(Submission, User.full_name)
        .outerjoin(User, User.id == Submission.submitted_by)
        .where(Submission.team_id == team.id)
        .order_by(Submission.version_no.desc())
    )
    history = [build_version(sub, name, lecturer=lecturer) for sub, name in rows.all()]
    return SubmissionView(
        team_id=team.id,
        campaign_id=campaign.id,
        campaign_status=campaign.status,
        can_upload=not lecturer and campaign.status in [str(state) for state in UPLOAD_STATES],
        limits=UploadLimits(
            proposal_mb=settings.max_upload_mb_proposal,
            slides_mb=settings.max_upload_mb_slides,
            proposal_types=list(PROPOSAL_EXTS),
            slides_types=list(SLIDES_EXTS),
        ),
        current=next((v for v in history if v.is_current), None),
        history=history,
    )


__all__ = [
    "PROPOSAL_EXTS",
    "SLIDES_EXTS",
    "SLOTS",
    "check_proposal",
    "check_slides",
    "clean_filename",
    "clear_slot",
    "current_submission",
    "read_upload",
    "set_video",
    "submission_view",
    "upload_proposal",
    "upload_slides",
    "validate_video_url",
    "video_provider",
]
