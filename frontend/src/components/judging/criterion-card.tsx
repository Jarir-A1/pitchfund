"use client";

import { Pencil, PenLine, ShieldCheck, ShieldOff } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { Meter } from "@/components/ui/data";
import { Notice } from "@/components/ui/feedback";
import { HighlightedText, QuoteBlock } from "@/components/ui/quote";
import { dateTime, score as fmtScore } from "@/lib/format";
import { OVERRIDE_REASONS, type ScorecardCriterion } from "@/lib/queries/judging";
import { OverrideDialog } from "./override-dialog";

function flagLabel(flag: string): string {
  const f = flag.toLowerCase();
  if (f.includes("stuff")) return "Possible keyword stuffing";
  if (f.includes("neutral")) return "Near neutralised text";
  const s = flag.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

export function CriterionCard({
  campaignId,
  teamId,
  criterion: c,
  canEdit,
}: {
  campaignId: string;
  teamId: string;
  criterion: ScorecardCriterion;
  canEdit: boolean;
}) {
  const [dialog, setDialog] = useState<null | "override" | "mark">(null);
  const escalated = c.status === "escalated";
  const verified = c.status === "verified";
  const shown = c.effective_score ?? null;

  return (
    <Card>
      <CardBody className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone="outline">{c.code}</Badge>
              <h3 className="text-[15px] font-semibold">{c.title}</h3>
              {verified && (
                <Badge tone="success" icon={<ShieldCheck />}>
                  Verified
                </Badge>
              )}
              {escalated && !c.overridden && (
                <Badge tone="danger" icon={<ShieldOff />}>
                  Escalated
                </Badge>
              )}
              {c.overridden && (
                <Badge tone="primary" icon={<PenLine />}>
                  Overridden
                </Badge>
              )}
              {c.status === "not_scored" && <Badge>Not scored</Badge>}
            </div>
            <p className="mt-1 text-[12.5px] text-fg-subtle">Weight {Math.round(c.weight * 100)}% of the rubric</p>
          </div>
          <div className="w-full sm:w-52">
            <div className="flex items-baseline justify-between">
              <span className="text-[12px] text-fg-subtle">Score</span>
              <span className="num text-[18px] font-semibold">{fmtScore(shown, c.max_score)}</span>
            </div>
            <Meter value={shown ?? 0} max={c.max_score} tone={shown === null ? "neutral" : "primary"} size="md" label={`${c.title} score`} />
            {c.overridden && <p className="num mt-1 text-right text-[12px] text-fg-subtle">AI scored {fmtScore(c.ai_score, c.max_score)}</p>}
          </div>
        </div>

        {escalated && (
          <Notice tone="danger" title="No verifiable quotation found">
            After {c.attempts} {c.attempts === 1 ? "attempt" : "attempts"} the AI could not quote the rubric and the proposal word for word.{" "}
            {c.overridden ? "You have marked this criterion by hand." : "Mark this criterion yourself before you publish."}
          </Notice>
        )}

        {c.rubric_quote && c.proposal_quote && (
          <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
            <QuoteBlock tone="rubric" source="Rubric level matched">
              {c.rubric_quote}
            </QuoteBlock>
            <QuoteBlock tone="proposal" source="Proposal evidence" meta={c.char_start !== null ? `characters ${c.char_start}-${c.char_end}` : undefined}>
              {c.proposal_quote}
            </QuoteBlock>
          </div>
        )}

        {c.context && (
          <div>
            <div className="mb-1 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">In context in the proposal</div>
            <div className="rounded-[var(--r)] border border-line bg-surface px-3 py-2.5">
              <HighlightedText text={c.context.text} ranges={[{ start: c.context.quote_start, end: c.context.quote_end, label: "The quoted passage" }]} />
            </div>
          </div>
        )}

        {c.flags.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            {c.flags.map((f) => (
              <Badge key={f} tone="warning">
                {flagLabel(f)}
              </Badge>
            ))}
          </div>
        )}

        {c.attempts > 0 && (
          <details className="group text-[13px]">
            <summary className="cursor-pointer select-none text-fg-muted hover:text-fg">
              {c.attempts} {c.attempts === 1 ? "attempt" : "attempts"}
              {c.failure_log.length > 0 && `, ${c.failure_log.length} failed the quote check`}
            </summary>
            {c.failure_log.length === 0 ? (
              <p className="mt-2 text-fg-muted">The first answer passed the quote check.</p>
            ) : (
              <ol className="mt-2 space-y-1.5">
                {c.failure_log.map((f, i) => (
                  <li key={i} className="rounded-[var(--r)] bg-surface-2 px-2.5 py-1.5 text-fg-muted">
                    <span className="font-medium text-fg">Attempt {f.attempt ?? i + 1}.</span> {f.message}
                  </li>
                ))}
              </ol>
            )}
          </details>
        )}

        {c.overrides.length > 0 && (
          <div>
            <div className="mb-1 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Override history</div>
            <ul className="divide-y divide-line rounded-[var(--r)] border border-line text-[13px]">
              {c.overrides.map((o) => (
                <li key={o.id} className="px-3 py-2">
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <span className="num font-medium">
                      {o.previous_score === null ? "Unmarked" : fmtScore(o.previous_score)} to {fmtScore(o.new_score, c.max_score)}
                    </span>
                    <span className="text-[12px] text-fg-subtle">
                      {o.created_by_name ?? "A lecturer"}, {dateTime(o.created_at)}
                    </span>
                  </div>
                  <p className="text-fg-muted">
                    {OVERRIDE_REASONS.find((r) => r.value === o.reason_category)?.label ?? o.reason_category}
                    {o.reason_text ? `: ${o.reason_text}` : ""}
                  </p>
                </li>
              ))}
            </ul>
          </div>
        )}

        {canEdit && c.score_id && (
          <div className="flex justify-end">
            {escalated ? (
              // An escalated criterion is always marked by hand, even when it already has a mark.
              <Button size="sm" variant={c.overridden ? "secondary" : "primary"} icon={<Pencil />} onClick={() => setDialog("mark")}>
                {c.overridden ? "Change your mark" : "Mark manually"}
              </Button>
            ) : (
              <Button size="sm" variant="secondary" icon={<Pencil />} onClick={() => setDialog("override")}>
                Override score
              </Button>
            )}
          </div>
        )}
      </CardBody>
      {dialog && <OverrideDialog campaignId={campaignId} teamId={teamId} criterion={c} mode={dialog} open onOpenChange={(o) => !o && setDialog(null)} />}
    </Card>
  );
}
