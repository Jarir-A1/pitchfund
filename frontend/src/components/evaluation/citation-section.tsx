"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Meter, Stat } from "@/components/ui/data";
import { Segmented } from "@/components/ui/field";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { HighlightedText, QuoteBlock } from "@/components/ui/quote";
import { api } from "@/lib/api";
import { num } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useCitationSample, useJudgingMutation, type CitationSampleItem, type CitationVerdict, type EvaluationSummary } from "@/lib/queries/judging";
import { NoteLine, Section } from "./parts";

const VERDICTS: { value: CitationVerdict; label: string }[] = [
  { value: "supports", label: "Supports" },
  { value: "partial", label: "Partly supports" },
  { value: "does_not_support", label: "Does not support" },
];

const rate = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${num(v * 100, 1)}%`);

function AuditItem({ cid, item, readOnly }: { cid: string; item: CitationSampleItem; readOnly: boolean }) {
  const audit = useJudgingMutation(
    cid,
    (verdict: CitationVerdict) => api.post(`/judge-scores/${item.score_id}/citation-audit`, { verdict }),
    { success: "Verdict saved." },
  );
  return (
    <li className="space-y-3 py-4 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h4 className="text-[13.5px] font-semibold">
          {item.team_code}, {item.criterion_code} {item.criterion_title}
        </h4>
        <span className="num text-[12.5px] text-fg-muted">
          Scored {num(item.score, 1)} of {num(item.max_score)}
        </span>
      </div>
      <div className="grid gap-3 xl:grid-cols-2">
        <QuoteBlock tone="rubric" source="Rubric">
          {item.rubric_quote}
        </QuoteBlock>
        <QuoteBlock tone="proposal" source="Proposal">
          {item.proposal_quote}
        </QuoteBlock>
      </div>
      <details className="text-[13px]">
        <summary className="cursor-pointer select-none text-fg-muted hover:text-fg">Read it in context</summary>
        <div className="mt-2 rounded-[var(--r)] border border-line bg-surface px-3 py-2.5">
          <HighlightedText text={item.context.text} ranges={[{ start: item.context.quote_start, end: item.context.quote_end }]} />
        </div>
      </details>
      <div role="group" aria-label={`Does this quotation support the score for ${item.team_code} ${item.criterion_code}?`} className="flex flex-wrap items-center gap-2">
        <span className="text-[13px] text-fg-muted">Does the proposal quote support the score?</span>
        {VERDICTS.map((v) => (
          <Button
            key={v.value}
            size="sm"
            variant="secondary"
            aria-pressed={item.verdict === v.value}
            disabled={readOnly || audit.isPending}
            className={cn(item.verdict === v.value && "border-primary bg-primary-soft text-link")}
            onClick={() => audit.mutate(v.value)}
          >
            {v.label}
          </Button>
        ))}
      </div>
    </li>
  );
}

export function CitationSection({ cid, summary, readOnly = false }: { cid: string; summary: EvaluationSummary; readOnly?: boolean }) {
  const c = summary.citations;
  const sample = useCitationSample(cid, !!c.run_id && c.audit_target > 0, Math.max(c.audit_target, 1));
  const [filter, setFilter] = useState<"todo" | "all">("todo");
  const [limit, setLimit] = useState(8);
  const items = (sample.data?.items ?? []).filter((i) => filter === "all" || !i.verdict);

  return (
    <Section
      title="Citation accuracy"
      description="Checks that the quotations the AI cites are real (automated) and that they really support the score (your audit)."
    >
      {!c.run_id ? (
        <p className="text-[13.5px] text-fg-muted">There is no official judging run yet, so there are no citations to check.</p>
      ) : (
        <>
          {c.run_is_stale && <Notice tone="warning">The run behind these figures is out of date because investing reopened.</Notice>}
          <div className="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-4">
            <Stat size="sm" label="Criteria judged" value={num(c.tasks)} />
            <Stat size="sm" label="Passed first time" value={rate(c.first_attempt_pass_rate)} />
            <Stat size="sm" label="Verified" value={rate(c.verified_share)} tone="funding" hint={`${num(c.verified)} criteria`} />
            <Stat size="sm" label="Escalated" value={rate(c.escalation_rate)} tone={c.escalated ? "danger" : "default"} hint={`${num(c.escalated)} criteria`} />
          </div>

          <div className="rounded-[var(--r-lg)] border border-line p-4">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h3 className="text-[14px] font-semibold">Manual audit</h3>
              <span className="text-[13px] text-fg-muted">
                <span className="num">{c.audited}</span> of <span className="num">{c.audit_target}</span> sampled citations audited
              </span>
            </div>
            <Meter className="mt-2" value={c.audited} max={Math.max(c.audit_target, 1)} tone="primary" size="md" label="Audit progress" />
            <div className="mt-3 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
              <Stat size="sm" label="Supports" value={num(c.supports)} tone="funding" />
              <Stat size="sm" label="Partly" value={num(c.partial)} />
              <Stat size="sm" label="Does not support" value={num(c.does_not_support)} tone={c.does_not_support ? "danger" : "default"} />
              <Stat size="sm" label="Supportive rate" value={rate(c.supportive_rate)} hint="Supports out of audited" />
            </div>
            <NoteLine note={c.note} />
          </div>

          {c.audit_target === 0 ? (
            <p className="text-[13.5px] text-fg-muted">No verified citations to audit.</p>
          ) : sample.isLoading ? (
            <Skeleton className="h-40 w-full" />
          ) : sample.isError ? (
            <Notice tone="danger">The audit sample could not be loaded.</Notice>
          ) : (
            <div>
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <p className="text-[12.5px] text-fg-subtle">The same random sample is shown every time (seed {sample.data?.seed}), so your audit can be repeated.</p>
                <Segmented
                  label="Show"
                  size="sm"
                  value={filter}
                  onChange={(v) => {
                    setFilter(v);
                    setLimit(8);
                  }}
                  options={[
                    { value: "todo", label: "To audit" },
                    { value: "all", label: "All" },
                  ]}
                />
              </div>
              {items.length === 0 ? (
                <p className="py-4 text-center text-[13.5px] text-fg-muted">Every sampled citation has a verdict.</p>
              ) : (
                <ul className="divide-y divide-line">
                  {items.slice(0, limit).map((i) => (
                    <AuditItem key={i.score_id} cid={cid} item={i} readOnly={readOnly} />
                  ))}
                </ul>
              )}
              {items.length > limit && (
                <div className="mt-3 text-center">
                  <Button variant="secondary" size="sm" onClick={() => setLimit(limit + 8)}>
                    Show more ({items.length - limit} left)
                  </Button>
                </div>
              )}
            </div>
          )}
        </>
      )}
    </Section>
  );
}
