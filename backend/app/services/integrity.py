"""Integrity report for the lecturer (FR27, NFR7, FR15, FR20; IR 3.7.6 Table 17).

Collusive investment ("I back you, you back me") was predicted by 27.3% of students and
named the leading worry by 5 of 7 lecturers (IR 3.4). It cannot be blocked outright:
small reciprocity looks exactly like genuine mutual interest. So it is MEASURED and put
in front of the lecturer before awards are confirmed. The same report lists text that
ingestion neutralised (prompt injection, NFR7), Judge evidence that looks like keyword
stuffing, wallet completion (FR15) and teams in low-visibility mode (FR20).

Reciprocity rule (SPEC 4.11), for two teams A and B:
    a_to_b   = net V$ from A's members' wallets into B   (b_to_a likewise)
    symmetry = min(a_to_b, b_to_a) / max(a_to_b, b_to_a)
    share    = min(a_to_b, b_to_a) / min(A's total outgoing, B's total outgoing)
    flagged  when both flows > 0, symmetry >= 0.5 and share >= 0.2
"Smaller team" is read as the team that invested less in total, the more cautious
reading: it flags a team that put a large part of its money into a partner team. (With
equal opening balances it is almost always also the team with fewer members.)
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text

from app.core.context import Scope
from app.db.enums import RunPurpose, RunStatus
from app.db.models import Campaign, JudgeRun, JudgeScore, RubricCriterion, Submission, Team
from app.schemas.integrity import (
    FlowEdge,
    FlowGraph,
    FlowNode,
    IntegrityReport,
    IntegrityTeamRef,
    LowVisibilityTeam,
    ReciprocityPair,
    ReciprocitySection,
    ReciprocityThresholds,
    SanitisationFlag,
    StuffingFlag,
    StuffingSection,
    WalletCompletionReport,
    WalletKindStats,
)
from app.services.access import load_campaign, require_lecturer
from app.services.ledger import campaign_teams, format_vd, min_required, student_teams

MIN_SYMMETRY = 0.5
MIN_SHARE = 0.2
MAX_SAMPLES = 3
SAMPLE_CHARS = 160
QUOTE_CHARS = 240

_FLAG_EXPLANATIONS = {
    "possible_keyword_stuffing": (
        "The quoted evidence mostly repeats the rubric's own vocabulary. Check that it demonstrates the "
        "criterion rather than just naming it."
    ),
    "quote_near_neutralised_text": (
        "The quoted evidence sits next to text that was removed as an instruction to the AI. Check the "
        "original submission."
    ),
}


# =============================================================================
# Pure computation (unit-tested without a database)
# =============================================================================
@dataclass
class Flows:
    """Money between teams. Keys of team_to_team are (source team, target team)."""

    team_to_team: dict[tuple[uuid.UUID, uuid.UUID], int] = field(default_factory=dict)
    edge_backers: dict[tuple[uuid.UUID, uuid.UUID], int] = field(default_factory=dict)
    from_outside: dict[uuid.UUID, int] = field(default_factory=dict)  # investors and team-less students
    outgoing: dict[uuid.UUID, int] = field(default_factory=dict)


@dataclass(frozen=True)
class PairFinding:
    team_a: uuid.UUID
    team_b: uuid.UUID
    a_to_b: int
    b_to_a: int
    a_outgoing: int
    b_outgoing: int
    symmetry: float
    share: float
    flagged: bool


def build_flows(
    nets: Iterable[tuple[uuid.UUID, uuid.UUID, int]], wallet_team: dict[uuid.UUID, uuid.UUID | None]
) -> Flows:
    """Turn net (wallet, target team, amount) holdings into team-to-team flows.

    A wallet's money flows FROM the team its owner belongs to; investors (and students
    not in a team) are 'outside' money and never part of a reciprocal pair."""
    team_to_team: dict[tuple[uuid.UUID, uuid.UUID], int] = defaultdict(int)
    edge_backers: dict[tuple[uuid.UUID, uuid.UUID], int] = defaultdict(int)
    from_outside: dict[uuid.UUID, int] = defaultdict(int)
    outgoing: dict[uuid.UUID, int] = defaultdict(int)
    for wallet_id, target, amount in nets:
        if amount <= 0:
            continue
        source = wallet_team.get(wallet_id)
        if source is None:
            from_outside[target] += amount
        elif source != target:  # self-investment is blocked by the trigger; defensive only
            team_to_team[(source, target)] += amount
            edge_backers[(source, target)] += 1
            outgoing[source] += amount
    return Flows(dict(team_to_team), dict(edge_backers), dict(from_outside), dict(outgoing))


def find_reciprocal_pairs(
    flows: Flows, *, min_symmetry: float = MIN_SYMMETRY, min_share: float = MIN_SHARE
) -> list[PairFinding]:
    """Every pair with money in both directions, flagged ones first (SPEC 4.11)."""
    seen: set[frozenset[uuid.UUID]] = set()
    findings: list[PairFinding] = []
    for (a, b), a_to_b in flows.team_to_team.items():
        pair = frozenset((a, b))
        b_to_a = flows.team_to_team.get((b, a), 0)
        if pair in seen or a_to_b <= 0 or b_to_a <= 0:
            continue
        seen.add(pair)
        smaller, larger = sorted((a_to_b, b_to_a))
        a_out, b_out = flows.outgoing.get(a, a_to_b), flows.outgoing.get(b, b_to_a)
        symmetry = smaller / larger
        share = smaller / min(a_out, b_out)  # min(out) >= smaller > 0, so share is in (0, 1]
        findings.append(
            PairFinding(
                team_a=a,
                team_b=b,
                a_to_b=a_to_b,
                b_to_a=b_to_a,
                a_outgoing=a_out,
                b_outgoing=b_out,
                symmetry=symmetry,
                share=share,
                flagged=symmetry >= min_symmetry and share >= min_share,
            )
        )
    return sorted(findings, key=lambda f: (not f.flagged, -min(f.a_to_b, f.b_to_a), -f.symmetry))


def flow_matrix(flows: Flows, team_ids: list[uuid.UUID]) -> list[list[int]]:
    """Square matrix in `team_ids` order: row = source team, column = target team."""
    return [[flows.team_to_team.get((source, target), 0) for target in team_ids] for source in team_ids]


def _short(value: Any, limit: int) -> str:
    flat = " ".join(str(value).split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _sample_text(sample: Any) -> str | None:
    """A removed-text sample is either a plain string or {"reason": ..., "text": ...}
    (rag/extract.py) / {"pattern": ..., "original": ...} (text-level sanitiser)."""
    if isinstance(sample, dict):
        for key in ("original", "snippet", "text", "match"):
            if sample.get(key):
                return str(sample[key])
        return None
    return str(sample) if sample else None


@dataclass(frozen=True)
class SanitisationSummary:
    injection_spans: int
    hidden_chars: int
    hidden_reasons: list[str]
    patterns: list[str]
    samples: list[str]
    flags: list[str]

    @property
    def has_findings(self) -> bool:
        return bool(self.injection_spans or self.hidden_chars or self.flags)


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def summarise_sanitisation(data: dict[str, Any] | None) -> SanitisationSummary:
    """Read submissions.sanitisation defensively: the ingestion module owns the exact JSON
    shape (SPEC 4.7, models.Submission), and an odd value must never break the report.

    Expected: {hidden_text_removed: int, hidden_samples: [{reason, text}], hidden_by_reason:
    {reason: chars}, injection_spans: [{pattern, original, ...}], flags: [str]}."""
    data = data if isinstance(data, dict) else {}
    spans = _as_list(data.get("injection_spans"))
    hidden = data.get("hidden_text_removed", 0)
    if isinstance(hidden, list):
        hidden_chars = len(hidden)
    elif isinstance(hidden, int | float) and not isinstance(hidden, bool):
        hidden_chars = max(0, int(hidden))
    else:
        hidden_chars = 0

    patterns: list[str] = []
    samples: list[str] = []
    for span in spans:
        pattern = span.get("pattern") if isinstance(span, dict) else None
        if pattern and str(pattern) not in patterns:
            patterns.append(str(pattern))
        snippet = _sample_text(span)
        if snippet and len(samples) < MAX_SAMPLES:
            samples.append(_short(snippet, SAMPLE_CHARS))

    reasons: list[str] = []
    by_reason = data.get("hidden_by_reason")
    if isinstance(by_reason, dict):
        reasons = [str(reason) for reason, count in by_reason.items() if count]
    for sample in _as_list(data.get("hidden_samples")):
        if isinstance(sample, dict) and sample.get("reason") and str(sample["reason"]) not in reasons:
            reasons.append(str(sample["reason"]))
        snippet = _sample_text(sample)
        if snippet and len(samples) < MAX_SAMPLES:
            samples.append(_short(snippet, SAMPLE_CHARS))

    flags = [str(flag) for flag in _as_list(data.get("flags")) if flag]
    return SanitisationSummary(len(spans), hidden_chars, reasons, patterns, samples, flags)


# =============================================================================
# Loading
# =============================================================================
async def _wallet_rows(s: Scope, campaign_id: uuid.UUID) -> list[Any]:
    return list(
        (
            await s.session.execute(
                text("SELECT id, user_id, kind, revoked_at FROM wallets WHERE campaign_id = :c"), {"c": campaign_id}
            )
        ).all()
    )


async def _net_holdings(s: Scope, campaign_id: uuid.UUID) -> list[tuple[uuid.UUID, uuid.UUID, int]]:
    rows = await s.session.execute(
        text(
            "SELECT wallet_id, team_id, SUM(CASE WHEN entry_type = 'INVEST' THEN amount ELSE -amount END) AS net "
            "FROM ledger_entries WHERE campaign_id = :c GROUP BY wallet_id, team_id"
        ),
        {"c": campaign_id},
    )
    return [(row.wallet_id, row.team_id, int(row.net)) for row in rows.all()]


def _ref(team: Team) -> IntegrityTeamRef:
    return IntegrityTeamRef(team_id=team.id, name=team.name, code=team.code)


# =============================================================================
# Report sections
# =============================================================================
def _pair_out(finding: PairFinding, teams: dict[uuid.UUID, Team]) -> ReciprocityPair:
    a, b = teams[finding.team_a], teams[finding.team_b]
    a_to_b, b_to_a, a_out, b_out = finding.a_to_b, finding.b_to_a, finding.a_outgoing, finding.b_outgoing
    if a.code > b.code:  # stable, readable order: lower team code first
        a, b, a_to_b, b_to_a, a_out, b_out = b, a, b_to_a, a_to_b, b_out, a_out
    explanation = (
        f"{a.name}'s members put {format_vd(a_to_b)} into {b.name}, and {b.name}'s members put "
        f"{format_vd(b_to_a)} into {a.name}. The flows are {finding.symmetry:.0%} symmetric and the smaller one is "
        f"{finding.share:.0%} of what the smaller team invested in total. "
    )
    if finding.flagged:
        explanation += "This can mean a private 'I back you, you back me' deal. Review it before confirming awards."
    else:
        explanation += "This is below the review thresholds and is listed for context only."
    return ReciprocityPair(
        team_a=_ref(a),
        team_b=_ref(b),
        a_to_b=a_to_b,
        b_to_a=b_to_a,
        a_outgoing=a_out,
        b_outgoing=b_out,
        symmetry=round(finding.symmetry, 3),
        share=round(finding.share, 3),
        flagged=finding.flagged,
        explanation=explanation,
    )


def _graph(
    flows: Flows,
    teams: list[Team],
    members: dict[uuid.UUID, int],
    incoming: dict[uuid.UUID, int],
    flagged_pairs: set[frozenset[uuid.UUID]],
) -> FlowGraph:
    flagged_teams = {team_id for pair in flagged_pairs for team_id in pair}
    from_teams: dict[uuid.UUID, int] = defaultdict(int)
    for (_source, target), amount in flows.team_to_team.items():
        from_teams[target] += amount
    nodes = [
        FlowNode(
            team_id=team.id,
            name=team.name,
            code=team.code,
            color_index=team.color_index,
            members=members.get(team.id, 0),
            outgoing=flows.outgoing.get(team.id, 0),
            incoming_total=incoming.get(team.id, 0),
            incoming_from_teams=from_teams.get(team.id, 0),
            incoming_from_investors=flows.from_outside.get(team.id, 0),
            low_visibility=team.low_visibility,
            flagged=team.id in flagged_teams,
        )
        for team in teams
    ]
    edges = [
        FlowEdge(
            source_team_id=source,
            target_team_id=target,
            amount=amount,
            backers=flows.edge_backers.get((source, target), 0),
            reciprocal=(target, source) in flows.team_to_team,
            flagged=frozenset((source, target)) in flagged_pairs,
        )
        for (source, target), amount in sorted(flows.team_to_team.items(), key=lambda item: -item[1])
    ]
    return FlowGraph(nodes=nodes, edges=edges, matrix=flow_matrix(flows, [team.id for team in teams]))


def _sanitisation_explanation(summary: SanitisationSummary) -> str:
    parts = []
    if summary.injection_spans:
        n = summary.injection_spans
        parts.append(f"{n} instruction-like passage{'s were' if n != 1 else ' was'} replaced")
    if summary.hidden_chars:
        parts.append(f"{summary.hidden_chars} characters of hidden text (white, tiny or off-page) were dropped")
    what = " and ".join(parts) or "The ingestion filter raised a flag"
    return (
        f"{what} before any AI model read this proposal. Removed text can never count as "
        "evidence; open the original file if it looks deliberate."
    )


async def _sanitisation(s: Scope, campaign_id: uuid.UUID) -> list[SanitisationFlag]:
    rows = await s.session.execute(
        select(Submission, Team)
        .join(Team, Team.id == Submission.team_id)
        .where(Submission.campaign_id == campaign_id, Submission.is_current.is_(True), Team.removed_at.is_(None))
        .order_by(Team.code)
    )
    flags: list[SanitisationFlag] = []
    for submission, team in rows.all():
        summary = summarise_sanitisation(submission.sanitisation)
        if not summary.has_findings:
            continue
        flags.append(
            SanitisationFlag(
                team=_ref(team),
                submission_id=submission.id,
                version_no=submission.version_no,
                injection_spans=summary.injection_spans,
                hidden_text_removed=summary.hidden_chars,
                hidden_reasons=summary.hidden_reasons,
                patterns=summary.patterns,
                samples=summary.samples,
                flags=summary.flags,
                explanation=_sanitisation_explanation(summary),
            )
        )
    return flags


async def _latest_official_run(s: Scope, campaign_id: uuid.UUID) -> JudgeRun | None:
    return (
        await s.session.execute(
            select(JudgeRun)
            .where(
                JudgeRun.campaign_id == campaign_id,
                JudgeRun.purpose == RunPurpose.OFFICIAL.value,
                JudgeRun.status == RunStatus.COMPLETED.value,
            )
            .order_by(JudgeRun.finished_at.desc().nulls_last(), JudgeRun.created_at.desc())
            .limit(1)
        )
    ).scalars().first()


async def _stuffing(s: Scope, campaign_id: uuid.UUID) -> StuffingSection:
    run = await _latest_official_run(s, campaign_id)
    explanation = (
        "The AI Judge flags evidence quotes that mostly repeat rubric vocabulary, or that sit next to removed "
        "text. Check that each quote demonstrates the criterion rather than merely naming it."
    )
    if run is None:
        return StuffingSection(run_id=None, run_finished_at=None, run_is_stale=False, flags=[], explanation=explanation)
    rows = await s.session.execute(
        select(JudgeScore, RubricCriterion, Team)
        .join(RubricCriterion, RubricCriterion.id == JudgeScore.criterion_id)
        .join(Team, Team.id == JudgeScore.team_id)
        .where(JudgeScore.run_id == run.id, JudgeScore.probe_variant_id.is_(None))
        .order_by(Team.code, RubricCriterion.position)
    )
    flags = [
        StuffingFlag(
            score_id=score.id,
            team=_ref(team),
            criterion_code=criterion.code,
            criterion_title=criterion.title,
            status=score.status,
            score=float(score.score) if score.score is not None else None,
            max_score=float(score.max_score),
            flags=[str(flag) for flag in score.flags],
            proposal_quote=_short(score.proposal_quote, QUOTE_CHARS) if score.proposal_quote else None,
            explanation=" ".join(_FLAG_EXPLANATIONS.get(str(flag), f"Flagged by the AI Judge: {flag}.") for flag in score.flags),
        )
        for score, criterion, team in rows.all()
        if score.flags
    ]
    return StuffingSection(
        run_id=run.id, run_finished_at=run.finished_at, run_is_stale=run.is_stale, flags=flags, explanation=explanation
    )


def _kind_stats(rows: list[tuple[bool, bool]], required: int) -> WalletKindStats:
    """rows = (active, complete) per wallet of one kind."""
    active = [complete for is_active, complete in rows if is_active]
    complete = sum(1 for done in active if done)
    return WalletKindStats(
        wallets=len(rows),
        active=len(active),
        complete=complete,
        completion_rate=round(complete / len(active), 4) if active else 0.0,
        min_required=required,
    )


def _wallet_completion(
    campaign: Campaign,
    teams: list[Team],
    wallets: list[Any],
    wallet_team: dict[uuid.UUID, uuid.UUID | None],
    nets: list[tuple[uuid.UUID, uuid.UUID, int]],
) -> WalletCompletionReport:
    distinct: dict[uuid.UUID, int] = defaultdict(int)
    invested: dict[uuid.UUID, int] = defaultdict(int)
    for wallet_id, _team, amount in nets:
        if amount > 0:
            distinct[wallet_id] += 1
            invested[wallet_id] += amount
    student_min = min_required(campaign, len(teams) - 1)
    investor_min = min_required(campaign, sum(1 for team in teams if not team.low_visibility))

    per_kind: dict[str, list[tuple[bool, bool]]] = {"student": [], "investor": []}
    excluded_wallets = excluded_amount = 0
    for wallet in wallets:
        if wallet.kind == "student":
            required = student_min if wallet_team.get(wallet.id) else min_required(campaign, len(teams))
        else:
            required = investor_min
        complete = distinct[wallet.id] >= required
        per_kind.setdefault(wallet.kind, []).append((wallet.revoked_at is None, complete))
        if campaign.exclude_incomplete_wallets and not complete and invested[wallet.id] > 0:
            excluded_wallets += 1
            excluded_amount += invested[wallet.id]
    explanation = (
        f"A wallet is complete once it backs at least {campaign.min_distinct_allocations} different "
        f"{'team' if campaign.min_distinct_allocations == 1 else 'teams'}, or every "
        "team available to its owner if there are fewer. "
    )
    if campaign.exclude_incomplete_wallets:
        explanation += "Money in incomplete wallets does not count towards the funding signal used for scoring."
    else:
        explanation += "Incomplete wallets still count towards the funding signal (the lecturer turned the rule off)."
    return WalletCompletionReport(
        min_distinct_allocations=campaign.min_distinct_allocations,
        exclude_incomplete_wallets=campaign.exclude_incomplete_wallets,
        students=_kind_stats(per_kind["student"], student_min),
        investors=_kind_stats(per_kind["investor"], investor_min),
        excluded_wallets=excluded_wallets,
        excluded_amount=excluded_amount,
        explanation=explanation,
    )


async def _low_visibility(s: Scope, campaign_id: uuid.UUID, teams: list[Team]) -> list[LowVisibilityTeam]:
    """Teams in low-visibility mode, with the reason a member gave when switching it on
    (read from the audit trail, the only place the reason is kept - FR20, FR31)."""
    hidden = [team for team in teams if team.low_visibility]
    if not hidden:
        return []
    rows = await s.session.execute(
        text(
            "SELECT DISTINCT ON (entity_id) entity_id, payload, created_at FROM audit_log "
            "WHERE campaign_id = :c AND action = 'team.low_visibility_changed' ORDER BY entity_id, id DESC"
        ),
        {"c": campaign_id},
    )
    latest = {row.entity_id: row for row in rows.all()}
    result = []
    for team in hidden:
        row = latest.get(str(team.id))
        payload = row.payload if row is not None and isinstance(row.payload, dict) else {}
        reason = payload.get("reason")
        result.append(
            LowVisibilityTeam(
                team=_ref(team),
                reason=str(reason) if reason else None,
                changed_at=row.created_at if row is not None else None,
            )
        )
    return result


def _plural(n: int, singular: str, plural: str | None = None) -> str:
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def _summary(
    pairs: list[ReciprocityPair],
    sanitisation: list[SanitisationFlag],
    stuffing: StuffingSection,
    wallets: WalletCompletionReport,
    low_visibility: list[LowVisibilityTeam],
) -> list[str]:
    lines: list[str] = []
    flagged = sum(1 for pair in pairs if pair.flagged)
    if flagged:
        lines.append(
            f"{_plural(flagged, 'pair')} of teams invested in each other enough to review before confirming awards."
        )
    else:
        lines.append("No pair of teams invested in each other enough to meet the review thresholds.")
    if sanitisation:
        n = len(sanitisation)
        lines.append(
            f"{_plural(n, 'current submission')} had hidden or instruction-like text removed before any AI model "
            f"read {'them' if n != 1 else 'it'}."
        )
    else:
        lines.append("No current submission needed text removed by the injection filter.")
    if stuffing.run_id is None:
        lines.append("The AI Judge has not completed an official run yet, so evidence has not been checked for keyword stuffing.")
    else:
        n = len(stuffing.flags)
        stale = " The run is stale because the campaign was reopened after it." if stuffing.run_is_stale else ""
        if n:
            lines.append(f"{_plural(n, 'Judge score')} in the latest run carry evidence flags (keyword stuffing or removed text).{stale}")
        else:
            lines.append(f"No Judge evidence in the latest run was flagged for keyword stuffing.{stale}")
    active = wallets.students.active + wallets.investors.active
    complete = wallets.students.complete + wallets.investors.complete
    line = f"{complete} of {active} active wallets are complete."
    if wallets.exclude_incomplete_wallets and wallets.excluded_amount:
        line += f" {format_vd(wallets.excluded_amount)} in incomplete wallets does not count towards the funding signal."
    lines.append(line)
    if low_visibility:
        n = len(low_visibility)
        lines.append(
            f"{_plural(n, 'team')} chose low-visibility mode, so external investors cannot see "
            f"{'their pitches' if n != 1 else 'its pitch'}."
        )
    return lines


# =============================================================================
# Public entry point
# =============================================================================
async def integrity_report(s: Scope, campaign_id: uuid.UUID) -> IntegrityReport:
    """Everything a lecturer should check before confirming awards (lecturer only)."""
    campaign = await load_campaign(s, campaign_id)
    require_lecturer(s, campaign)
    teams = await campaign_teams(s, campaign_id)
    team_by_id = {team.id: team for team in teams}
    team_of_user = await student_teams(s, campaign_id)
    members: dict[uuid.UUID, int] = defaultdict(int)
    for team in team_of_user.values():
        members[team.id] += 1

    wallets = await _wallet_rows(s, campaign_id)
    wallet_team: dict[uuid.UUID, uuid.UUID | None] = {
        w.id: (team_of_user[w.user_id].id if w.kind == "student" and w.user_id in team_of_user else None) for w in wallets
    }
    nets = await _net_holdings(s, campaign_id)
    active_nets = [(w, t, amount) for w, t, amount in nets if t in team_by_id]  # removed teams were refunded
    flows = build_flows(active_nets, wallet_team)
    incoming: dict[uuid.UUID, int] = defaultdict(int)
    for _wallet, team_id, amount in active_nets:
        if amount > 0:
            incoming[team_id] += amount

    findings = find_reciprocal_pairs(flows)
    pairs = [_pair_out(finding, team_by_id) for finding in findings]
    flagged_pairs = {frozenset((f.team_a, f.team_b)) for f in findings if f.flagged}
    sanitisation = await _sanitisation(s, campaign_id)
    stuffing = await _stuffing(s, campaign_id)
    wallet_stats = _wallet_completion(campaign, teams, wallets, wallet_team, nets)
    low_visibility = await _low_visibility(s, campaign_id, teams)

    return IntegrityReport(
        campaign_id=campaign.id,
        campaign_status=campaign.status,
        generated_at=datetime.now(UTC),
        reciprocity=ReciprocitySection(
            thresholds=ReciprocityThresholds(min_symmetry=MIN_SYMMETRY, min_share=MIN_SHARE),
            flagged_count=len(flagged_pairs),
            pairs=pairs,
            explanation=(
                "A pair is flagged when both teams' members invested in each other, the two flows are at least "
                f"{MIN_SYMMETRY:.0%} symmetric, and the smaller flow is at least {MIN_SHARE:.0%} of the smaller team's "
                "total investing. A flag is a prompt to look, not proof of collusion."
            ),
        ),
        graph=_graph(flows, teams, members, incoming, flagged_pairs),
        sanitisation=sanitisation,
        stuffing=stuffing,
        wallets=wallet_stats,
        low_visibility_teams=low_visibility,
        items_to_review=len(flagged_pairs) + len(sanitisation) + len(stuffing.flags),
        summary=_summary(pairs, sanitisation, stuffing, wallet_stats, low_visibility),
    )
