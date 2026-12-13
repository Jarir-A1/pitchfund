"""The evaluation lab (IR 3.8; NFR4, NFR13): three checks on one dashboard.

The evaluation runs end to end in offline mode: real ingestion and retrieval feed the offline
judge through the background job (run_pending_jobs), and the dashboard is checked for what
each check must report. Agreement uses synthetic blind marks.
"""

from __future__ import annotations

import csv
import io
import json
import uuid
import zipfile
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from app.services import evaluation
from app.worker.runner import run_pending_jobs
from tests.conftest import login
from tests.test_campaigns import audit_rows, error_of
from tests.test_judge import judged_campaign


def lab_url(world: dict[str, Any], path: str = "") -> str:
    return f"/api/campaigns/{world['campaign']}/evaluation{path}"


async def lab_summary(client: Any, world: dict[str, Any]) -> dict[str, Any]:
    response = await client.get(lab_url(world))
    assert response.status_code == 200, response.text
    return response.json()


async def official_run(client: Any, world: dict[str, Any]) -> None:
    response = await client.post(f"/api/campaigns/{world['campaign']}/judging/runs")
    assert response.status_code == 202, response.text
    await run_pending_jobs()


# =============================================================================
# Pure helpers
# =============================================================================
def test_time_estimates_are_padded_and_rounded_up_to_five_minutes():
    assert evaluation._estimate_minutes(16, 60) == (25, 30)  # Quick on two proposals, four criteria
    assert evaluation._estimate_minutes(0, 60) == (5, 10)    # never "0 minutes"
    assert evaluation._estimate_minutes(7, 1.5) == (10, 15)  # a few seconds of work still errs on the long side


def test_csv_cells_never_become_live_formulas():
    assert evaluation._cell("=1+1") == "'=1+1"  # OWASP CSV injection
    assert evaluation._cell("@SUM(A1)") == "'@SUM(A1)"
    assert evaluation._cell(3.5) == 3.5 and evaluation._cell(None) == "" and evaluation._cell(True) == "true"


def _fake_lab(scores_by_run: list[list[float]]) -> evaluation._Lab:
    """One proposal, one criterion (max 25, five bands of 5 points), judged once per run."""
    rubric_id, submission, criterion = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    study = uuid.uuid4()
    runs, scores = [], {}
    for index, values in enumerate(scores_by_run, start=1):
        run = SimpleNamespace(
            id=uuid.uuid4(), purpose="consistency", status="completed", study_id=study, run_index=index,
            created_at=datetime(2026, 12, 13, 10, index, tzinfo=UTC), finished_at=datetime(2026, 12, 13, 11, index, tzinfo=UTC),
            retrieval_params={"rubric_id": str(rubric_id), "study": {"preset": "standard"}},
        )
        runs.append(run)
        scores[run.id] = [
            SimpleNamespace(submission_id=submission, criterion_id=criterion, status="verified", score=value)
            for value in values
        ]
    c1 = SimpleNamespace(
        id=criterion, rubric_id=rubric_id, code="C1", title="Market", max_score=25, levels=[], position=0, weight=1,
    )
    return evaluation._Lab(campaign=None, runs=runs, scores=scores, criteria={criterion: c1}, official=None)  # type: ignore[arg-type]


def test_consistency_passes_within_one_band_and_fails_beyond_it():
    steady = evaluation._consistency(_fake_lab([[18], [20], [22]]))  # spread 4 points <= one band (5)
    assert steady.status == "pass" and (steady.items, steady.within_band) == (1, 1) and steady.judgements == 3
    assert steady.criteria[0].band_width == 5 and steady.criteria[0].largest_change == 4

    moved = evaluation._consistency(_fake_lab([[10], [20]]))  # 10 points: two bands
    assert moved.status == "fail" and moved.within_band == 0 and "C1" in (moved.note or "")


# =============================================================================
# Running the evaluation
# =============================================================================
async def test_quick_preset_judges_every_proposal_twice(client, factory, owner_db):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    summary = await lab_summary(client, world)
    assert summary["can_run"] and summary["proposals"] == 2 and summary["progress"] is None
    assert summary["consistency"]["status"] == "not_run" and summary["evidence"]["status"] == "not_run"
    assert summary["checks_measured"] == 0
    quick, standard = summary["presets"]
    assert (quick["key"], quick["judgements"], quick["new_runs"]) == ("quick", 2, 2)  # no official run to reuse
    assert (standard["key"], standard["judgements"], standard["new_runs"]) == ("standard", 3, 3)
    assert (quick["minutes_low"], quick["minutes_high"]) == (25, 30)  # 16 tasks at a free plan's pace

    response = await client.post(lab_url(world, "/runs"), json={"preset": "quick"})
    assert response.status_code == 202, response.text
    runs = response.json()["runs"]
    assert [r["run_index"] for r in runs] == [1, 2] and all(r["purpose"] == "consistency" for r in runs)
    assert {r["study_id"] for r in runs} == {response.json()["study_id"]}
    # One evaluation at a time: a second click must not queue another batch of runs.
    error_of(await client.post(lab_url(world, "/runs"), json={"preset": "standard"}), 409, "CANNOT_RUN_EVALUATION")
    error_of(await client.post(lab_url(world, "/runs"), json={"preset": "full"}), 422, "VALIDATION_ERROR")
    running = await lab_summary(client, world)
    assert running["can_run"] is False and running["consistency"]["status"] == "running"
    progress = running["progress"]
    assert progress["preset"] == "quick" and progress["runs_total"] == 2 and progress["tasks_total"] == 16
    assert progress["tasks_done"] == 0 and progress["minutes_left"] >= 1

    await run_pending_jobs()
    done = await lab_summary(client, world)
    assert done["progress"] is None and done["can_run"]
    consistency = done["consistency"]
    assert consistency["preset"] == "quick" and consistency["judgements"] == 2 and consistency["items"] > 0
    # The offline judge at temperature 0 gives identical repeated scores: every one within a band.
    assert consistency["status"] == "pass" and consistency["within_band"] == consistency["items"]
    assert len(consistency["criteria"]) == 4 and consistency["measured_at"]
    [row] = await audit_rows(owner_db, world["campaign"], "evaluation.study_started")
    assert row["payload"]["preset"] == "quick" and row["payload"]["runs"] == 2


async def test_standard_preset_counts_the_official_run_as_the_first_judgement(client, factory):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    await official_run(client, world)
    summary = await lab_summary(client, world)
    standard = next(p for p in summary["presets"] if p["key"] == "standard")
    assert standard["judgements"] == 3 and standard["new_runs"] == 2

    response = await client.post(lab_url(world, "/runs"), json={"preset": "standard"})
    assert response.status_code == 202, response.text
    assert [r["run_index"] for r in response.json()["runs"]] == [2, 3]
    await run_pending_jobs()
    consistency = (await lab_summary(client, world))["consistency"]
    assert consistency["preset"] == "standard" and consistency["judgements"] == 3


async def test_an_empty_body_means_the_quick_preset(client, factory):
    world = await judged_campaign(factory, teams=1)
    await login(client, world["lecturer"]["email"])
    response = await client.post(lab_url(world, "/runs"))
    assert response.status_code == 202, response.text
    assert len(response.json()["runs"]) == 2


async def test_stop_cancels_unfinished_runs_and_keeps_the_rest(client, factory, owner_db):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    nothing = await client.post(lab_url(world, "/stop"))  # idempotent: nothing running, nothing cancelled
    assert nothing.status_code == 200 and nothing.json() == {"cancelled": 0, "kept": 0}
    assert (await client.post(lab_url(world, "/runs"), json={"preset": "quick"})).status_code == 202

    stopped = await client.post(lab_url(world, "/stop"))
    assert stopped.status_code == 200, stopped.text
    assert stopped.json() == {"cancelled": 2, "kept": 0}
    summary = await lab_summary(client, world)
    assert summary["progress"] is None and summary["can_run"]
    assert summary["consistency"]["status"] == "not_run" and summary["consistency"]["judgements"] == 0
    assert len(await audit_rows(owner_db, world["campaign"], "evaluation.study_stopped")) == 1
    assert len(await audit_rows(owner_db, world["campaign"], "judge.run_cancelled")) == 2


# =============================================================================
# The evidence and agreement checks
# =============================================================================
async def test_evidence_check_reads_the_official_run(client, factory, owner_db):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    await official_run(client, world)
    evidence = (await lab_summary(client, world))["evidence"]
    rows = await owner_db.fetch("SELECT status, attempts FROM judge_scores")
    verified = sum(1 for r in rows if r["status"] == "verified")
    escalated = sum(1 for r in rows if r["status"] == "escalated")
    assert evidence["scores"] == 8 and evidence["verified"] == verified and evidence["escalated"] == escalated
    assert evidence["verified_share"] == round(verified / 8, 4)
    assert evidence["status"] == ("pass" if verified / 8 >= evaluation.EVIDENCE_PASS_SHARE else "fail")
    assert evidence["first_try"] == sum(1 for r in rows if r["status"] == "verified" and r["attempts"] == 1)
    assert (evidence["note"] is None) == (escalated == 0)


async def test_blind_marking_hides_ai_scores_and_agreement_uses_the_marks(client, factory, owner_db):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    await official_run(client, world)
    before = (await lab_summary(client, world))["agreement"]
    assert before["status"] == "not_run" and "Blind marking" in before["note"] and before["total_items"] == 8

    sheet = (await client.get(lab_url(world, "/blind-marking"))).json()
    assert sheet["total_items"] == 8 and sheet["marked_items"] == 0
    assert [s["label"] for s in sheet["submissions"]] == ["Proposal 1", "Proposal 2"]
    # Blind: no AI score, quote or team identity anywhere in the payload.
    assert all(set(s) == {"submission_id", "label", "word_count", "proposal_text", "marks"} for s in sheet["submissions"])
    raw = json.dumps(sheet)
    assert "rubric_quote" not in raw and "ai_score" not in raw
    for name in await owner_db.fetch("SELECT name FROM teams WHERE campaign_id = $1", world["campaign"]):
        assert name["name"] not in raw

    ai = await owner_db.fetch("SELECT submission_id, criterion_id, score, status FROM judge_scores")
    criterion = sheet["criteria"][0]
    bad = {"submission_id": str(ai[0]["submission_id"]), "criterion_id": criterion["id"], "score": criterion["max_score"] + 1}
    error_of(await client.put(lab_url(world, "/marks"), json={"marks": [bad]}), 422, "VALIDATION_ERROR", "marks[0].score")
    twice = {**bad, "score": 1}
    error_of(await client.put(lab_url(world, "/marks"), json={"marks": [twice, twice]}), 422, "VALIDATION_ERROR")

    # Synthetic marks: the lecturer agrees exactly with every verified AI score and gives
    # 0 where the AI escalated (those cells have no AI score and must drop out).
    marks = [
        {"submission_id": str(r["submission_id"]), "criterion_id": str(r["criterion_id"]),
         "score": float(r["score"]) if r["status"] == "verified" else 0}
        for r in ai
    ]
    response = await client.put(lab_url(world, "/marks"), json={"marks": marks})
    assert response.status_code == 200, response.text
    assert response.json() == {"saved": 8, "marked_items": 8, "total_items": 8}

    agreement = (await lab_summary(client, world))["agreement"]
    verified = sum(1 for r in ai if r["status"] == "verified")
    assert agreement["marked_items"] == 8 and agreement["compared"] == verified
    if verified >= evaluation.MIN_AGREEMENT_ITEMS and agreement["kappa"] is not None:
        # Identical marks: perfect agreement, no gap.
        assert agreement["kappa"] == 1.0 and agreement["kappa_label"] == "almost perfect" and agreement["status"] == "pass"
        assert agreement["mean_difference"] == 0.0 and len(agreement["criteria"]) == 4
        # Two proposals cannot be ranked, and the dashboard says why instead of a bare dash.
        assert agreement["ranking"] is None and "at least three proposals" in agreement["note"]
    else:
        assert agreement["status"] == "not_run" and agreement["note"]


async def test_export_zip_holds_the_dashboard_and_the_scores(client, factory):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    await official_run(client, world)
    response = await client.get(lab_url(world, "/export.zip"))
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert "attachment" in response.headers["content-disposition"]
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert set(archive.namelist()) == {"summary.json", "scores.csv", "agreement.csv"}
    scores = list(csv.DictReader(io.StringIO(archive.read("scores.csv").decode())))
    assert len(scores) == 8 and {r["purpose"] for r in scores} == {"official"}
    summary = json.loads(archive.read("summary.json"))
    assert summary["campaign_id"] == str(world["campaign"]) and summary["evidence"]["scores"] == 8


# =============================================================================
# Access and lifecycle
# =============================================================================
async def test_lab_is_lecturer_only_and_follows_the_lifecycle(client, factory):
    world = await judged_campaign(factory, teams=1)
    student = await factory.user("student")
    await login(client, student["email"])
    error_of(await client.get(lab_url(world)), 403, "FORBIDDEN")
    error_of(await client.post(lab_url(world, "/runs"), json={}), 403, "FORBIDDEN")
    other = await factory.user("lecturer")
    await login(client, other["email"])  # another lecturer's campaign is invisible (NFR1)
    error_of(await client.get(lab_url(world)), 404, "NOT_FOUND")

    await login(client, world["lecturer"]["email"])
    open_campaign = await factory.campaign(world["lecturer"]["id"], status="open")
    error_of(await client.get(lab_url({"campaign": open_campaign})), 409, "INVALID_STATE")
    await factory.advance(world["campaign"], "archived")
    summary = await lab_summary(client, world)  # results stay readable when archived
    assert summary["can_run"] is False and summary["run_problem"] and summary["presets"] == []
    error_of(await client.post(lab_url(world, "/runs"), json={}), 409, "INVALID_STATE")
    mark = {"submission_id": str(uuid.uuid4()), "criterion_id": str(uuid.uuid4()), "score": 1}
    error_of(await client.put(lab_url(world, "/marks"), json={"marks": [mark]}), 409, "INVALID_STATE")
