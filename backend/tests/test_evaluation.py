"""Module I: the evaluation lab (IR 3.8; NFR4, NFR5, NFR6, NFR13).

Studies run end to end in offline mode: real ingestion and retrieval feed the offline
judge through the background job (run_pending_jobs), and the lab summary is checked for
the numbers each study must report. Agreement uses synthetic blind marks.
"""

from __future__ import annotations

import csv
import io
import json
import uuid
import zipfile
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
# Probe text helpers (pure functions)
# =============================================================================
def test_padding_adds_forty_percent_neutral_words_and_trimming_drops_least_relevant_sentences():
    text = "Our market is students. Revenue comes from fees.\n\nThe weather was nice. Costs are low."
    padded = evaluation.pad_text(text)
    assert padded.startswith("Our market is students.")
    assert evaluation.word_count(padded) >= 1.4 * evaluation.word_count(text)

    trimmed = evaluation.trim_text(text, ["Market. The target market is defined.", "Revenue. Revenue model is clear."])
    assert "weather" not in trimmed and "market" in trimmed and "Revenue" in trimmed


# =============================================================================
# Consistency (NFR4)
# =============================================================================
async def test_consistency_study_reports_spread_icc_and_nfr4_per_condition(client, factory, owner_db):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    response = await client.post(lab_url(world, "/consistency"), json={"repeats": 2})
    assert response.status_code == 202, response.text
    study = response.json()
    assert study["note"] is None and len(study["runs"]) == 4
    assert {r["condition_label"] for r in study["runs"]} == {"A: temperature 0.0", "B: temperature 0.7"}
    assert {r["study_id"] for r in study["runs"]} == {study["study_id"]}
    # One study at a time: a second click must not queue another batch of runs.
    error_of(await client.post(lab_url(world, "/consistency"), json={}), 409, "STUDY_IN_PROGRESS")
    assert len((await lab_summary(client, world))["running"]) == 4

    await run_pending_jobs()
    result = (await lab_summary(client, world))["consistency"][0]
    assert result["complete"] and result["note"] is None and result["model"].startswith("offline")
    by_label = {c["label"]: c for c in result["conditions"]}
    assert all(c["completed_runs"] == 2 and len(c["criteria"]) == 4 for c in by_label.values())
    scored = [c for c in by_label["A: temperature 0.0"]["criteria"] if c["items"]]
    assert scored, "the offline judge verified at least one criterion"
    for item in scored:  # temperature 0: identical repeated scores -> no spread, NFR4 holds
        assert item["mean_sd"] == 0 and item["share_beyond_one_band"] == 0 and item["passes_nfr4"] is True
        assert item["band_width"] > 0 and set(item["icc"]) == {"value", "p_value", "n", "note"}
    assert by_label["A: temperature 0.0"]["failing_criteria"] == []
    assert len(await audit_rows(owner_db, world["campaign"], "evaluation.study_started")) == 1


async def test_consistency_says_so_when_the_model_ignores_temperature(client, factory, monkeypatch):
    world = await judged_campaign(factory, teams=1)
    reasoning_model = SimpleNamespace(supports_temperature=False)
    monkeypatch.setattr(evaluation, "get_client", lambda spec: reasoning_model)
    await login(client, world["lecturer"]["email"])
    response = await client.post(lab_url(world, "/consistency"), json={"repeats": 1})
    assert response.status_code == 202, response.text
    study = response.json()
    assert "Temperature not supported by" in study["note"] and "default-sampling variance" in study["note"]
    assert all(r["temperature"] is None for r in study["runs"])  # NFR13: nothing pretends to be 0.0 / 0.7
    assert "default-sampling variance" in (await lab_summary(client, world))["consistency"][0]["note"]


# =============================================================================
# Order (NFR5) and length probes
# =============================================================================
async def test_order_probe_correlates_position_with_score(client, factory):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    error_of(await client.post(lab_url(world, "/order-probe"), json={"permutations": 6}), 422, "VALIDATION_ERROR")
    response = await client.post(lab_url(world, "/order-probe"), json={"permutations": 3})
    assert response.status_code == 202, response.text
    runs = response.json()["runs"]
    assert len(runs) == 3 and len({r["random_seed"] for r in runs}) == 3

    await run_pending_jobs()
    order = (await lab_summary(client, world))["order"][0]
    assert order["complete"] and order["completed_runs"] == 3 and 1 <= order["distinct_orders"] <= 2
    assert order["position_vs_score"]["n"] > 0
    # Offline at temperature 0: the order never changes a score, so the within-task test has no variance.
    assert order["position_vs_deviation"]["value"] is None and "no order effect" in order["note"]


async def test_length_probe_judges_original_padded_and_trimmed_variants(client, factory, owner_db):
    world = await judged_campaign(factory, teams=1)
    submission_id = await owner_db.fetchval("SELECT id FROM submissions WHERE team_id = $1", world["teams"][0])
    await login(client, world["lecturer"]["email"])
    error_of(await client.post(lab_url(world, "/length-probe"), json={"submission_id": str(uuid.uuid4())}), 404, "NOT_FOUND")
    response = await client.post(lab_url(world, "/length-probe"), json={"submission_id": str(submission_id)})
    assert response.status_code == 202, response.text
    variants = {v["kind"]: v for v in response.json()["probe_variants"]}
    assert set(variants) == {"original", "padded", "trimmed"}
    assert variants["padded"]["word_count"] >= 1.4 * variants["original"]["word_count"]
    assert variants["trimmed"]["word_count"] < variants["original"]["word_count"]
    chunked = await owner_db.fetchval(
        "SELECT count(DISTINCT source_id) FROM document_chunks WHERE source_type = 'proposal' AND source_id = ANY($1::uuid[])",
        [uuid.UUID(v["id"]) for v in variants.values()],
    )
    assert chunked == 3

    await run_pending_jobs()
    study = (await lab_summary(client, world))["length"][0]
    assert study["complete"] and study["submission_id"] == str(submission_id)
    assert [v["kind"] for v in study["variants"]] == ["original", "padded", "trimmed"]
    assert all(v["verified"] + v["escalated"] == 4 for v in study["variants"])
    assert await owner_db.fetchval("SELECT count(*) FROM judge_scores WHERE probe_variant_id IS NOT NULL") == 12


# =============================================================================
# Official-run measures: citations, blind marking + agreement, export
# =============================================================================
async def test_citation_sample_is_seeded_and_audit_verdicts_are_counted(client, factory, owner_db):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    error_of(await client.get(lab_url(world, "/citation-sample")), 409, "NO_OFFICIAL_RUN")
    await official_run(client, world)

    sample = (await client.get(lab_url(world, "/citation-sample?size=3"))).json()
    again = (await client.get(lab_url(world, "/citation-sample?size=3"))).json()
    assert [i["score_id"] for i in sample["items"]] == [i["score_id"] for i in again["items"]]  # NFR13
    assert 0 < sample["size"] <= 3 and sample["total_verified"] >= sample["size"]
    item = sample["items"][0]
    context = item["context"]
    assert context["text"][context["quote_start"] : context["quote_end"]] == item["proposal_quote"]

    url = f"/api/judge-scores/{item['score_id']}/citation-audit"
    assert (await client.post(url, json={"verdict": "supports"})).status_code == 200
    response = await client.post(url, json={"verdict": "partial", "note": "Only half of the claim."})
    assert response.status_code == 200 and response.json()["verdict"] == "partial"
    assert await owner_db.fetchval("SELECT count(*) FROM citation_audits") == 1  # replaced, not duplicated
    error_of(await client.post(url, json={"verdict": "maybe"}), 422, "VALIDATION_ERROR")

    citations = (await lab_summary(client, world))["citations"]
    assert citations["audited"] == 1 and citations["partial"] == 1 and citations["supportive_rate"] == 0
    assert citations["tasks"] == 8 and citations["verified"] + citations["escalated"] == 8
    assert 0 <= citations["first_attempt_pass_rate"] <= citations["verified_share"] <= 1
    assert len(await audit_rows(owner_db, world["campaign"], "evaluation.citation_audited")) == 2


async def test_blind_marking_hides_ai_scores_and_agreement_uses_the_marks(client, factory, owner_db):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    await official_run(client, world)

    sheet = (await client.get(lab_url(world, "/blind-marking"))).json()
    assert sheet["total_items"] == 8 and sheet["marked_items"] == 0
    assert [s["label"] for s in sheet["submissions"]] == ["Proposal 1", "Proposal 2"]
    # Blind: no AI score, quote or team identity anywhere in the payload.
    assert all(set(s) == {"submission_id", "label", "word_count", "proposal_text", "marks"} for s in sheet["submissions"])
    raw = json.dumps(sheet)
    assert "rubric_quote" not in raw and "ai_score" not in raw
    for name in await owner_db.fetch("SELECT name FROM teams WHERE campaign_id = $1", world["campaign"]):
        assert name["name"] not in raw

    ai = await owner_db.fetch("SELECT submission_id, criterion_id, score, max_score, status FROM judge_scores")
    criterion = sheet["criteria"][0]
    bad = {"submission_id": str(ai[0]["submission_id"]), "criterion_id": criterion["id"], "score": criterion["max_score"] + 1}
    error_of(await client.put(lab_url(world, "/marks"), json={"marks": [bad]}), 422, "VALIDATION_ERROR", "marks[0].score")
    twice = {**bad, "score": 1}
    error_of(await client.put(lab_url(world, "/marks"), json={"marks": [twice, twice]}), 422, "VALIDATION_ERROR")

    # Synthetic marks: the lecturer agrees exactly with every verified AI score and gives
    # 0 where the AI escalated (those items have no AI score and must drop out).
    marks = [
        {"submission_id": str(r["submission_id"]), "criterion_id": str(r["criterion_id"]),
         "score": float(r["score"]) if r["status"] == "verified" else 0}
        for r in ai
    ]
    response = await client.put(lab_url(world, "/marks"), json={"marks": marks})
    assert response.status_code == 200, response.text
    assert response.json() == {"saved": 8, "marked_items": 8, "total_items": 8}

    summary = await lab_summary(client, world)
    agreement = summary["agreement"]
    regression = summary["length_regression"]  # AI score against word count over the official run
    assert regression["run_id"] == summary["official_run_id"] and regression["n"] <= 2
    verified = sum(1 for r in ai if r["status"] == "verified")
    assert agreement["available"] and agreement["marked_items"] == 8 and agreement["paired_items"] == verified
    assert len(agreement["criteria"]) == 4
    assert agreement["overall_kappa"]["value"] in (None, 1.0)  # identical marks: perfect or undefined, never lower
    if agreement["icc"]["value"] is not None:
        assert abs(agreement["icc"]["value"] - 1.0) < 1e-9
    assert (agreement["note"] is None) == (verified == 8)


async def test_export_zip_contains_every_csv_and_neutralises_formulas(client, factory):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    await official_run(client, world)
    sample = (await client.get(lab_url(world, "/citation-sample?size=1"))).json()
    score_id = sample["items"][0]["score_id"]
    await client.post(f"/api/judge-scores/{score_id}/citation-audit", json={"verdict": "supports", "note": "=1+1"})

    response = await client.get(lab_url(world, "/export.zip"))
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert "attachment" in response.headers["content-disposition"]
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert set(archive.namelist()) == {
        "scores.csv", "consistency.csv", "order.csv", "length.csv", "citations.csv",
        "agreement.csv", "fairness.csv", "overrides.csv", "report.json",
    }
    scores = list(csv.DictReader(io.StringIO(archive.read("scores.csv").decode())))
    assert len(scores) == 8 and {r["purpose"] for r in scores} == {"official"}
    citations = list(csv.DictReader(io.StringIO(archive.read("citations.csv").decode())))
    assert citations[0]["note"] == "'=1+1"  # OWASP CSV injection: never a live formula
    report = json.loads(archive.read("report.json"))
    assert report["campaign_id"] == str(world["campaign"]) and report["citations"]["audited"] == 1


# =============================================================================
# Fairness (NFR6)
# =============================================================================
async def test_fairness_reports_groups_of_three_and_suppresses_smaller_ones(client, factory, owner_db):
    lecturer = await factory.user("lecturer")
    campaign = await factory.campaign(lecturer["id"], status="locked")
    for language in ("english_first", "english_first", "english_first", "english_additional"):
        student = await factory.user("student")
        await factory.team(campaign, lecturer["id"], members=[student["id"]])
        await owner_db.execute(
            "INSERT INTO user_demographics (user_id, language_background, residency, consented_at) VALUES ($1, $2, $3, now())",
            student["id"], language, "prefer_not",
        )
    await login(client, lecturer["email"])
    fairness = (await lab_summary(client, {"campaign": campaign}))["fairness"]
    groups = {(g["dimension"], g["group"]): g for g in fairness["groups"]}
    assert groups[("language", "english_first")]["teams"] == 3
    suppressed = groups[("language", "suppressed")]  # one english_additional team: never reported alone
    assert suppressed["teams"] == 1 and suppressed["mean_funding"] is None and "insufficient data" in suppressed["note"]
    assert ("language", "english_additional") not in groups
    assert groups[("residency", "undeclared")]["teams"] == 4
    language = next(c for c in fairness["comparisons"] if c["dimension"] == "language")
    assert "Insufficient data" in language["note"] and language["rubric_cohens_d"]["value"] is None
    assert fairness["note"]  # no official run yet: rubric means are not available


# =============================================================================
# Permissions and lifecycle
# =============================================================================
async def test_lab_is_lecturer_only_and_follows_the_lifecycle(client, factory):
    world = await judged_campaign(factory, teams=1)
    student = await factory.user("student")
    await login(client, student["email"])
    error_of(await client.get(lab_url(world)), 403, "FORBIDDEN")
    error_of(await client.post(lab_url(world, "/consistency"), json={}), 403, "FORBIDDEN")
    other = await factory.user("lecturer")
    await login(client, other["email"])  # another lecturer's campaign is invisible (NFR1)
    error_of(await client.get(lab_url(world)), 404, "NOT_FOUND")

    await login(client, world["lecturer"]["email"])
    open_campaign = await factory.campaign(world["lecturer"]["id"], status="open")
    error_of(await client.get(lab_url({"campaign": open_campaign})), 409, "INVALID_STATE")
    await factory.advance(world["campaign"], "archived")
    summary = await lab_summary(client, world)  # results stay readable when archived
    assert summary["can_start_studies"] is False and summary["start_problem"]
    error_of(await client.post(lab_url(world, "/consistency"), json={}), 409, "INVALID_STATE")
    mark = {"submission_id": str(uuid.uuid4()), "criterion_id": str(uuid.uuid4()), "score": 1}
    error_of(await client.put(lab_url(world, "/marks"), json={"marks": [mark]}), 409, "INVALID_STATE")
