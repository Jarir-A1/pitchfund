"""Module I: the evaluation lab (IR 3.8; NFR4, NFR5, NFR6, NFR13).

The evaluation runs end to end in offline mode: real ingestion and retrieval feed the offline
judge through the background job (run_pending_jobs), and the lab summary is checked for
the numbers each study must report. Agreement uses synthetic blind marks.
"""

from __future__ import annotations

import csv
import io
import json
import uuid
import zipfile
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from app.services import evaluation, judge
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
# Running the evaluation: presets, estimates, counterbalanced orders
# =============================================================================
def test_time_estimates_are_padded_and_rounded_up_to_five_minutes():
    assert evaluation._estimate_minutes(20, 60) == (25, 30)  # Quick on TST101: 20 calls of ~1 minute
    assert evaluation._estimate_minutes(28, 60) == (35, 40)  # Standard: 28 calls
    assert evaluation._estimate_minutes(0, 60) == (5, 10)    # never "0 minutes"
    assert evaluation._estimate_minutes(7, 1.5) == (10, 15)  # 11 seconds of work still errs on the long side


def test_counterbalanced_seed_avoids_orders_already_used():
    ids = [str(uuid.uuid4()) for _ in range(3)]
    orders = {tuple(judge.submission_order(seed, ids)) for seed in range(1, 400)}
    assert len(orders) == 6
    used = sorted(orders)[:5]
    seed = judge.counterbalanced_seed(ids, used)
    assert tuple(judge.submission_order(seed, ids)) == sorted(orders)[5]  # the only order left
    pair = [str(uuid.uuid4()) for _ in range(2)]
    first = judge.submission_order(1, pair)
    both = [first, list(reversed(first))]
    for _ in range(20):  # every order used: the next run still differs from the last one
        assert judge.submission_order(judge.counterbalanced_seed(pair, both), pair) != both[-1]


async def test_quick_preset_judges_every_proposal_twice_and_probes_length(client, factory, owner_db):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    plan = (await lab_summary(client, world))["plan"]
    assert plan["proposals"] == 2 and plan["criteria"] == 4 and plan["official_run_reused"] is False
    assert plan["speed_measured"] is False and plan["daily_token_budget"] is None
    quick = next(p for p in plan["presets"] if p["key"] == "quick")
    assert quick["repeats"] == 2 and quick["new_runs"] == 3 and quick["ai_calls"] == 2 * 2 * 4 + 3 * 4
    assert (quick["minutes_low"], quick["minutes_high"]) == (35, 40) and quick["over_budget"] is False

    response = await client.post(lab_url(world, "/runs"), json={"preset": "quick"})
    assert response.status_code == 202, response.text
    started = response.json()
    runs = started["runs"]
    assert started["note"] is None and len(runs) == 3 and {r["study_id"] for r in runs} == {started["study_id"]}
    consistency = [r for r in runs if r["purpose"] == "consistency"]
    assert [r["run_index"] for r in consistency] == [1, 2]
    assert {r["condition_label"] for r in consistency} == {"Temperature 0.0"}
    assert all(r["temperature"] == 0.0 and r["temperature_applied"] for r in runs)
    assert consistency[0]["submission_order"] != consistency[1]["submission_order"]  # counterbalanced
    assert {v["kind"] for v in started["probe_variants"]} == {"original", "padded", "trimmed"}
    # One evaluation at a time: a second click must not queue another batch of runs.
    error_of(await client.post(lab_url(world, "/runs"), json={"preset": "standard"}), 409, "STUDY_IN_PROGRESS")
    error_of(await client.post(lab_url(world, "/runs"), json={"preset": "full"}), 422, "VALIDATION_ERROR")
    summary = await lab_summary(client, world)
    assert summary["can_start_studies"] is False and summary["can_add_runs"] is False
    active = summary["active"]
    assert active["preset"] == "quick" and active["runs_total"] == 3 and active["tasks_total"] == 28
    assert active["tasks_done"] == 0 and active["minutes_left"] >= 1

    await run_pending_jobs()
    summary = await lab_summary(client, world)
    assert summary["active"] is None and summary["can_start_studies"] and summary["can_add_runs"]
    study = summary["consistency"][0]
    assert study["preset"] == "quick" and study["baseline_run_id"] is None and study["planned_repeats"] == 2
    assert study["complete"] and study["note"] is None and study["model"].startswith("offline")
    [condition] = study["conditions"]
    assert condition["completed_runs"] == 2 and len(condition["criteria"]) == 4
    scored = [c for c in condition["criteria"] if c["items"]]
    assert scored, "the offline judge verified at least one criterion"
    for item in scored:  # temperature 0: identical repeated scores -> no spread
        assert item["mean_sd"] == 0 and item["share_beyond_one_band"] == 0 and item["consistent"] is True
        assert item["band_width"] > 0 and set(item["icc"]) == {"value", "p_value", "n", "note"}
    order = summary["order"][0]
    assert order["completed_runs"] == 2 and order["distinct_orders"] == 2 and order["position_vs_score"]["n"] > 0
    assert order["position_vs_deviation"]["value"] is None and "no order effect" in order["note"]
    length = summary["length"][0]
    assert length["complete"] and [v["kind"] for v in length["variants"]] == ["original", "padded", "trimmed"]
    assert all(v["verified"] + v["escalated"] == 4 for v in length["variants"])
    chunked = await owner_db.fetchval(
        "SELECT count(DISTINCT source_id) FROM document_chunks WHERE source_type = 'proposal' AND source_id = ANY($1::uuid[])",
        [uuid.UUID(v["id"]) for v in started["probe_variants"]],
    )
    assert chunked == 3
    [row] = await audit_rows(owner_db, world["campaign"], "evaluation.study_started")
    assert row["payload"]["preset"] == "quick" and row["payload"]["runs"] == 3


async def test_standard_preset_counts_the_official_run_as_the_first_repeat(client, factory):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    await official_run(client, world)
    summary = await lab_summary(client, world)
    official = summary["official_run_id"]
    plan = summary["plan"]
    assert plan["official_run_reused"] is True and plan["speed_measured"] is True
    standard = next(p for p in plan["presets"] if p["key"] == "standard")
    assert standard["repeats"] == 3 and standard["new_runs"] == 3 and standard["ai_calls"] == 2 * 2 * 4 + 3 * 4

    response = await client.post(lab_url(world, "/runs"))  # an empty body means Standard
    assert response.status_code == 202, response.text
    consistency = [r for r in response.json()["runs"] if r["purpose"] == "consistency"]
    assert [r["run_index"] for r in consistency] == [2, 3]
    official_order = (await client.get(f"/api/judge-runs/{official}")).json()["submission_order"]
    assert consistency[0]["submission_order"] != official_order  # a different order from the official run

    await run_pending_jobs()
    summary = await lab_summary(client, world)
    study = summary["consistency"][0]
    assert study["preset"] == "standard" and study["baseline_run_id"] == official
    assert study["conditions"][0]["completed_runs"] == 3
    order = summary["order"][0]
    assert order["completed_runs"] == 3 and order["distinct_orders"] == 2
    assert "only 2 different orders exist" in order["note"]


async def test_stop_keeps_finished_runs_and_more_runs_extend_the_study(client, factory, owner_db):
    world = await judged_campaign(factory)
    await login(client, world["lecturer"]["email"])
    nothing = await client.post(lab_url(world, "/stop"))  # idempotent: nothing running, nothing cancelled
    assert nothing.status_code == 200 and nothing.json() == {"cancelled": 0, "kept": 0}
    error_of(await client.post(lab_url(world, "/more-runs"), json={"runs": 1}), 409, "CANNOT_ADD_RUNS")
    error_of(await client.post(lab_url(world, "/more-runs"), json={"runs": 4}), 422, "VALIDATION_ERROR")
    assert (await client.post(lab_url(world, "/runs"), json={"preset": "quick"})).status_code == 202
    await run_pending_jobs()

    response = await client.post(lab_url(world, "/more-runs"), json={"runs": 2})
    assert response.status_code == 202, response.text
    added = response.json()["runs"]
    assert [r["run_index"] for r in added] == [3, 4] and all(r["purpose"] == "consistency" for r in added)
    stopped = await client.post(lab_url(world, "/stop"))
    assert stopped.status_code == 200, stopped.text
    assert stopped.json() == {"cancelled": 2, "kept": 3}
    summary = await lab_summary(client, world)
    assert summary["active"] is None and summary["running"] == []
    study = summary["consistency"][0]
    assert study["complete"] and study["conditions"][0]["completed_runs"] == 2  # the cancelled runs do not count
    assert len(await audit_rows(owner_db, world["campaign"], "evaluation.study_stopped")) == 1
    assert len(await audit_rows(owner_db, world["campaign"], "judge.run_cancelled")) == 2

    assert (await client.post(lab_url(world, "/more-runs"))).status_code == 202
    await run_pending_jobs()
    study = (await lab_summary(client, world))["consistency"][0]
    assert study["conditions"][0]["completed_runs"] == 3


async def test_the_lab_says_so_when_the_model_ignores_temperature(client, factory, monkeypatch):
    world = await judged_campaign(factory, teams=1)
    reasoning_model = SimpleNamespace(supports_temperature=False)
    monkeypatch.setattr(evaluation, "get_client", lambda spec: reasoning_model)
    monkeypatch.setattr(judge, "get_client", lambda spec: reasoning_model)
    await login(client, world["lecturer"]["email"])
    response = await client.post(lab_url(world, "/runs"), json={"preset": "quick"})
    assert response.status_code == 202, response.text
    study = response.json()
    assert "Temperature not supported by" in study["note"] and "default-sampling variance" in study["note"]
    assert not any(r["temperature_applied"] for r in study["runs"])  # nothing pretends the setting was used
    assert {r["condition_label"] for r in study["runs"] if r["purpose"] == "consistency"} == {"Provider default"}
    assert "default-sampling variance" in (await lab_summary(client, world))["consistency"][0]["note"]


async def test_daily_token_budget_warns_before_a_run(client, factory, monkeypatch):
    world = await judged_campaign(factory)
    config = evaluation.get_ai_config()
    budgeted = replace(config, judge=replace(config.judge, daily_tokens=50_000))
    monkeypatch.setattr(evaluation, "get_ai_config", lambda: budgeted)
    await login(client, world["lecturer"]["email"])
    plan = (await lab_summary(client, world))["plan"]
    assert plan["daily_token_budget"] == 50_000 and plan["tokens_used_24h"] == 0
    by_key = {p["key"]: p for p in plan["presets"]}
    assert by_key["quick"]["tokens"] == 28 * 4000  # no timed run yet: 4,000 tokens per call
    assert by_key["quick"]["over_budget"] and by_key["standard"]["over_budget"]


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
    assert suppressed["teams"] == 1 and suppressed["mean_funding"] is None and "Insufficient data" in suppressed["note"]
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
    error_of(await client.post(lab_url(world, "/runs"), json={}), 403, "FORBIDDEN")
    other = await factory.user("lecturer")
    await login(client, other["email"])  # another lecturer's campaign is invisible (NFR1)
    error_of(await client.get(lab_url(world)), 404, "NOT_FOUND")

    await login(client, world["lecturer"]["email"])
    open_campaign = await factory.campaign(world["lecturer"]["id"], status="open")
    error_of(await client.get(lab_url({"campaign": open_campaign})), 409, "INVALID_STATE")
    await factory.advance(world["campaign"], "archived")
    summary = await lab_summary(client, world)  # results stay readable when archived
    assert summary["can_start_studies"] is False and summary["start_problem"]
    error_of(await client.post(lab_url(world, "/runs"), json={}), 409, "INVALID_STATE")
    assert summary["plan"] is None and summary["can_add_runs"] is False
    mark = {"submission_id": str(uuid.uuid4()), "criterion_id": str(uuid.uuid4()), "score": 1}
    error_of(await client.put(lab_url(world, "/marks"), json={"marks": [mark]}), 409, "INVALID_STATE")
