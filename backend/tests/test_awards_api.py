"""Module H: overrides, award decisions, publication, revision and role-aware results
(SPEC 4.10; FR25-FR27, FR29, FR30; IR 3.6.1).

The judged state is written directly (a confirmed rubric, ready proposals, a completed run
and its scores) so each rule is tested quickly and with known numbers; the verified rows
still pass the database's evidence-gate trigger. Proposals come from the real service.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from app.db.models import Campaign, JudgeRun
from app.db.session import SecurityContext, tenant_session
from app.services import awards
from tests.conftest import login
from tests.test_campaigns import audit_rows, error_of
from tests.test_ledger_api import World, add_investor, build_world, seed_invest

CANONICAL = (
    "C1 Market analysis\nThe team estimates market size with cited sources.\n"
    "C2 Financial plan\nThe forecast states pricing assumptions and costs.\n"
)
DESCRIPTORS = ("The team estimates market size with cited sources.", "The forecast states pricing assumptions and costs.")
RUBRIC_QUOTES = ("estimates market size with cited sources", "states pricing assumptions and costs")
PROPOSAL_QUOTES = ("We surveyed forty students and found a market of 2,000 buyers.", "Our price of five ringgit covers delivery costs.")
MAX_SCORES = (10, 20)


@dataclass
class Judged:
    world: World
    investor: dict[str, Any]
    codes: list[str]
    run_id: uuid.UUID

    @property
    def campaign(self) -> uuid.UUID:
        return self.world.campaign


async def judged_review(factory: Any, owner_db: Any, marks: list[list[float | None]]) -> Judged:
    """Three teams (Alpha, Bravo, Charlie) in review with award proposals.

    marks[team][criterion] is the verified score, or None for an escalated criterion.
    Funding: Alpha 300 (Bravo's lead 100 + investor 200), Bravo 300, Charlie 0."""
    world = await build_world(factory, teams=3, status="open", min_distinct_allocations=0, exclude_incomplete_wallets=False)
    owner, campaign = world.owner, world.campaign
    rubric = await owner_db.fetchval(
        """INSERT INTO rubrics (campaign_id, owner_lecturer_id, version_no, source_text, canonical_text, status)
           VALUES ($1, $2, 1, $3, $3, 'confirmed') RETURNING id""",
        campaign, owner, CANONICAL,
    )
    criteria = []
    for i, descriptor in enumerate(DESCRIPTORS):
        start = CANONICAL.index(descriptor)
        criteria.append(await owner_db.fetchval(
            """INSERT INTO rubric_criteria (rubric_id, campaign_id, owner_lecturer_id, code, title, descriptor_text,
                                            char_start, char_end, max_score, weight, position)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 0.5, $10) RETURNING id""",
            rubric, campaign, owner, f"C{i + 1}", f"Criterion {i + 1}", descriptor, start, start + len(descriptor),
            MAX_SCORES[i], i,
        ))
    submissions = []
    for team in world.teams:
        text = f"Our pitch. {PROPOSAL_QUOTES[0]} {PROPOSAL_QUOTES[1]} Thank you."
        submissions.append(await owner_db.fetchval(
            """INSERT INTO submissions (team_id, campaign_id, owner_lecturer_id, version_no, proposal_text, proposal_status)
               VALUES ($1, $2, $3, 1, $4, 'ready') RETURNING id""",
            team, campaign, owner, text,
        ))
    await factory.advance(campaign, "funding")
    investor, investor_wallet = await add_investor(factory, world)
    await seed_invest(owner_db, world, world.wallets[1], world.teams[0], 100)
    await seed_invest(owner_db, world, investor_wallet, world.teams[0], 200)
    await seed_invest(owner_db, world, world.wallets[0], world.teams[1], 300)
    await factory.advance(campaign, "locked")

    run_id = await owner_db.fetchval(
        """INSERT INTO judge_runs (campaign_id, owner_lecturer_id, status, provider, model_name, model_family, prompt_version,
                                   embedding_model, retrieval_params, random_seed, total_tasks, completed_tasks, finished_at)
           VALUES ($1, $2, 'completed', 'offline', 'offline-judge', 'offline', 'judge-v1.0', 'bge', $3, 7, 6, 6, now())
           RETURNING id""",
        campaign, owner, json.dumps({"rubric_id": str(rubric)}),
    )
    for t, (team, submission) in enumerate(zip(world.teams, submissions, strict=True)):
        text = await owner_db.fetchval("SELECT proposal_text FROM submissions WHERE id = $1", submission)
        for c, criterion in enumerate(criteria):
            score = marks[t][c]
            if score is None:
                await owner_db.execute(
                    """INSERT INTO judge_scores (run_id, submission_id, criterion_id, team_id, campaign_id, owner_lecturer_id,
                                                 status, max_score, attempts, failure_log)
                       VALUES ($1, $2, $3, $4, $5, $6, 'escalated', $7, 3, '[{"attempt": 1, "reason": "no_evidence", "message": "x"}]')""",
                    run_id, submission, criterion, team, campaign, owner, MAX_SCORES[c],
                )
                continue
            r_start, p_start = CANONICAL.index(RUBRIC_QUOTES[c]), text.index(PROPOSAL_QUOTES[c])
            await owner_db.execute(
                """INSERT INTO judge_scores (run_id, submission_id, criterion_id, team_id, campaign_id, owner_lecturer_id,
                       status, score, max_score, rubric_quote, rubric_char_start, rubric_char_end,
                       proposal_quote, char_start, char_end, flags)
                   VALUES ($1, $2, $3, $4, $5, $6, 'verified', $7, $8, $9, $10, $11, $12, $13, $14, '["possible_keyword_stuffing"]')""",
                run_id, submission, criterion, team, campaign, owner, score, MAX_SCORES[c],
                RUBRIC_QUOTES[c], r_start, r_start + len(RUBRIC_QUOTES[c]),
                PROPOSAL_QUOTES[c], p_start, p_start + len(PROPOSAL_QUOTES[c]),
            )
    await factory.advance(campaign, "review")
    async with tenant_session(SecurityContext.system([owner])) as session:
        await awards.propose_awards(session, await session.get(Campaign, campaign), await session.get(JudgeRun, run_id))
    codes = [await owner_db.fetchval("SELECT code FROM teams WHERE id = $1", t) for t in world.teams]
    return Judged(world, investor, codes, run_id)


def awards_by_team(body: dict[str, Any], judged: Judged) -> dict[str, tuple[int | None, str | None]]:
    names = dict(zip(judged.codes, ("Alpha", "Bravo", "Charlie"), strict=True))
    return {names[r["team_code"]]: (r["ai_proposed_rank"], r["final_award"]) for r in body["rows"]}


def score_values(payload: Any) -> list[Any]:
    """Every non-null value under a key that names a score, anywhere in the payload."""
    found: list[Any] = []
    if isinstance(payload, dict):
        for key, value in payload.items():
            if ("score" in key or key in ("r_norm", "f_norm")) and value is not None and not isinstance(value, (dict, list)):
                found.append((key, value))
            found += score_values(value)
    elif isinstance(payload, list):
        for item in payload:
            found += score_values(item)
    return found


COMPLETE = [[8, 16], [6, 12], [4, 8]]


# =============================================================================
async def test_publish_needs_acknowledgement_and_every_team_complete(client, factory, owner_db):
    judged = await judged_review(factory, owner_db, [[8, 16], [6, 12], [4, None]])
    await login(client, judged.world.students[0]["email"])
    error_of(await client.get(f"/api/campaigns/{judged.campaign}/results"), 409, "RESULTS_NOT_PUBLISHED")

    await login(client, judged.world.lecturer["email"])
    url = f"/api/campaigns/{judged.campaign}/awards/publish"
    error_of(await client.post(url, json={"acknowledge_integrity": False}), 422, "ACKNOWLEDGEMENT_REQUIRED", "acknowledge_integrity")
    error = error_of(await client.post(url, json={"acknowledge_integrity": True}), 409, "PUBLISH_BLOCKED")
    assert judged.codes[2] in error["message"]  # names the incomplete team
    overview = (await client.get(f"/api/campaigns/{judged.campaign}/judging")).json()
    assert overview["can_publish"] is False
    charlie = next(r for r in overview["proposals"] if r["team_code"] == judged.codes[2])
    assert (charlie["is_complete"], charlie["escalations"], charlie["ai_proposed_rank"]) == (False, 1, None)


async def test_override_marks_an_escalated_criterion_and_recomputes_proposals(client, factory, owner_db):
    judged = await judged_review(factory, owner_db, [[8, 16], [6, 12], [4, None]])
    score_id = await owner_db.fetchval("SELECT id FROM judge_scores WHERE status = 'escalated'")
    url = f"/api/judge-scores/{score_id}/override"
    body = {"new_score": 18, "reason_category": "escalated_manual_mark", "reason_text": "Marked from the forecast table."}

    await login(client, judged.world.students[2]["email"])
    error_of(await client.post(url, json=body), 403, "FORBIDDEN")
    await login(client, judged.world.lecturer["email"])
    error_of(await client.post(url, json={**body, "reason_category": "too_harsh"}), 422, "VALIDATION_ERROR", "reason_category")
    error_of(await client.post(url, json={**body, "new_score": 25}), 422, "VALIDATION_ERROR", "new_score")
    error_of(await client.post(url, json={**body, "reason_text": "bad\x00text"}), 422, "VALIDATION_ERROR")

    response = await client.post(url, json=body)
    assert response.status_code == 200, response.text
    card = response.json()
    c2 = next(c for c in card["criteria"] if c["code"] == "C2")
    assert (c2["status"], c2["ai_score"], c2["effective_score"], c2["overridden"]) == ("escalated", None, 18.0, True)
    assert c2["overrides"][0]["reason_text"] == body["reason_text"]
    assert (card["rubric_score"], card["is_complete"]) == (65.0, True)  # 0.5*4/10 + 0.5*18/20
    [entry] = await audit_rows(owner_db, judged.campaign, "score.overridden")
    assert (entry["payload"]["new_score"], entry["payload"]["criterion"]) == (18, "C2")

    # Charlie now ranks between Alpha and Bravo: C = 0.9*0.25 + 0.1*0 = 0.225 > Bravo's 0.1.
    overview = (await client.get(f"/api/campaigns/{judged.campaign}/judging")).json()
    assert awards_by_team({"rows": overview["proposals"]}, judged) == {
        "Alpha": (1, "1st"), "Charlie": (2, "2nd"), "Bravo": (3, "3rd"),
    }
    assert overview["can_publish"] is True


async def test_publish_then_results_are_role_aware(client, factory, owner_db):
    judged = await judged_review(factory, owner_db, COMPLETE)
    await login(client, judged.world.lecturer["email"])
    response = await client.post(f"/api/campaigns/{judged.campaign}/awards/publish", json={"acknowledge_integrity": True})
    assert response.status_code == 200, response.text
    assert response.json()["campaign_status"] == "published"
    assert all(r["published_at"] and r["final_rank"] for r in response.json()["rows"])
    assert [a["payload"]["to"] for a in await audit_rows(owner_db, judged.campaign, "campaign.transition")] == ["published"]
    assert len(await audit_rows(owner_db, judged.campaign, "award.published")) == 1

    # Student (Alpha): podium, own scorecard with quotes, ranking order without anyone's scores.
    await login(client, judged.world.students[0]["email"])
    student = (await client.get(f"/api/campaigns/{judged.campaign}/results")).json()
    assert [(p["award"], p["display_name"]) for p in student["podium"]] == [("1st", "Alpha"), ("2nd", "Bravo"), ("3rd", "Charlie")]
    assert [r["display_name"] for r in student["ranking"]] == ["Alpha", "Bravo", "Charlie"]
    card = student["own_team"]["scorecard"]
    assert card["rubric_score"] == 80.0 and student["own_team"]["rank"] == 1
    assert all(c["proposal_quote"] and c["flags"] == [] and c["failure_log"] == [] for c in card["criteria"])
    assert [k for k, _ in score_values({**student, "own_team": None})] == []  # nothing about other teams
    error_of(await client.get(f"/api/campaigns/{judged.campaign}/judging/teams/{judged.world.teams[1]}"), 403, "FORBIDDEN")

    # Investor: podium, funding and backed teams' awards - never a rubric or composite score.
    await login(client, judged.investor["email"])
    investor = (await client.get(f"/api/campaigns/{judged.campaign}/results")).json()
    assert score_values(investor) == []
    assert (investor["own_team"], investor["ranking"], investor["rows"]) == (None, None, None)
    assert [(b["display_name"], b["my_investment"], b["award"]) for b in investor["backed_teams"]] == [("Alpha", 200, "1st")]
    assert {f["display_name"]: f["total"] for f in investor["funding"]} == {"Alpha": 300, "Bravo": 300, "Charlie": 0}


async def test_moving_an_award_then_revising_published_results(client, factory, owner_db):
    judged = await judged_review(factory, owner_db, COMPLETE)
    charlie = judged.world.teams[2]
    await login(client, judged.world.lecturer["email"])
    url = f"/api/campaigns/{judged.campaign}/awards/{charlie}"
    error_of(await client.put(url, json={"final_award": "funding_prize"}), 422, "INVALID_AWARD", "final_award")
    response = await client.put(url, json={"final_award": "1st", "adjustment_note": "Best live pitch"})
    assert response.status_code == 200, response.text
    assert awards_by_team(response.json(), judged) == {"Alpha": (1, None), "Bravo": (2, "2nd"), "Charlie": (3, "1st")}
    [changed] = await audit_rows(owner_db, judged.campaign, "award.changed")
    assert (changed["payload"]["to"], changed["payload"]["taken_from"]) == ("1st", judged.codes[0])

    error_of(await client.post(f"/api/campaigns/{judged.campaign}/awards/revise", json={"reason": "Appeal"}), 409, "INVALID_STATE")
    await client.post(f"/api/campaigns/{judged.campaign}/awards/publish", json={"acknowledge_integrity": True})
    published = {r["team_code"]: r["final_rank"] for r in (await client.get(f"/api/campaigns/{judged.campaign}/results")).json()["rows"]}
    assert published[judged.codes[2]] == 1  # the lecturer's 1st fixes the published rank (FR29)
    error_of(await client.put(url, json={"final_award": None}), 409, "INVALID_STATE")

    revise = f"/api/campaigns/{judged.campaign}/awards/revise"
    error_of(await client.post(revise, json={"reason": " "}), 422, "VALIDATION_ERROR")
    response = await client.post(revise, json={"reason": "Late appeal accepted"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["campaign_status"] == "review" and all(r["published_at"] is None for r in body["rows"])
    assert awards_by_team(body, judged)["Charlie"] == (3, "1st")  # decisions carried into the new proposals
    history = await owner_db.fetchval(
        "SELECT count(*) FROM awards WHERE campaign_id = $1 AND superseded_at IS NOT NULL AND published_at IS NOT NULL",
        judged.campaign,
    )
    assert history == 3  # the published version is kept
    assert len(await audit_rows(owner_db, judged.campaign, "award.revised")) == 1
    await login(client, judged.world.students[0]["email"])
    error_of(await client.get(f"/api/campaigns/{judged.campaign}/results"), 409, "RESULTS_NOT_PUBLISHED")
