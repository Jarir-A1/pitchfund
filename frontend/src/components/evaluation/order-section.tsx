"use client";

import { Play } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { KeyValue } from "@/components/ui/data";
import { Field, Input } from "@/components/ui/field";
import type { EvaluationSummary } from "@/lib/queries/judging";
import { announceNote, NoteLine, PassBadge, pText, Section, StartProblem, StudyDate, statText, useStartStudy } from "./parts";

/** Order bias passes when position in the batch is not significantly related to the score. */
function verdict(stat: { value: number | null; p_value?: number | null }): boolean | null {
  if (stat.value === null || stat.p_value === null || stat.p_value === undefined) return null;
  return stat.p_value >= 0.05;
}

export function OrderSection({ cid, summary }: { cid: string; summary: EvaluationSummary }) {
  const [perms, setPerms] = useState("3");
  const start = useStartStudy<{ permutations: number }>(cid, "order-probe", "The order study");
  const n = Number(perms);
  const valid = Number.isInteger(n) && n >= 2 && n <= 5;
  const latest = [...summary.order].sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
  const v1 = latest ? verdict(latest.position_vs_score) : null;
  const v2 = latest ? verdict(latest.position_vs_deviation) : null;
  const overall = v1 === null && v2 === null ? null : v1 !== false && v2 !== false;

  return (
    <Section
      title="Order bias"
      description="Judges the proposals in several random orders to check that a proposal's place in the queue does not change its score (NFR5)."
      failure="the position of a proposal in the batch is significantly related to its score (Spearman p below 0.05)."
      actions={
        <form
          className="flex items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (valid) start.mutate({ permutations: n }, { onSuccess: announceNote });
          }}
        >
          <Field label="Different orders" htmlFor="perms">
            <Input id="perms" type="number" min={2} max={5} className="h-9 w-24" value={perms} invalid={!valid} onChange={(e) => setPerms(e.target.value)} />
          </Field>
          <Button type="submit" icon={<Play />} loading={start.isPending} disabled={!summary.can_start_studies || !valid}>
            Run study
          </Button>
        </form>
      }
    >
      <StartProblem summary={summary} />
      {!latest ? (
        <p className="text-[13.5px] text-fg-muted">No order study yet.</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <StudyDate at={latest.created_at} />
            <Badge>{latest.completed_runs} runs, {latest.distinct_orders} different orders</Badge>
            {!latest.complete && (
              <Badge tone="ai" live>
                Still running
              </Badge>
            )}
            <PassBadge pass={overall} passLabel="No order bias found" failLabel="Order bias found" />
          </div>
          <div className="grid gap-5 md:grid-cols-2">
            <div>
              <h3 className="mb-2 text-[13px] font-semibold">Position and score</h3>
              <KeyValue
                dense
                items={[
                  { label: "Spearman rho", value: <span className="num">{statText(latest.position_vs_score)}</span> },
                  { label: "p-value", value: <span className="num">{pText(latest.position_vs_score.p_value)}</span> },
                  { label: "Pairs compared", value: <span className="num">{latest.position_vs_score.n ?? 0}</span> },
                  { label: "Result", value: <PassBadge pass={v1} /> },
                ]}
              />
              <NoteLine note={latest.position_vs_score.note} />
            </div>
            <div>
              <h3 className="mb-2 text-[13px] font-semibold">Position and drift from the average</h3>
              <KeyValue
                dense
                items={[
                  { label: "Spearman rho", value: <span className="num">{statText(latest.position_vs_deviation)}</span> },
                  { label: "p-value", value: <span className="num">{pText(latest.position_vs_deviation.p_value)}</span> },
                  { label: "Pairs compared", value: <span className="num">{latest.position_vs_deviation.n ?? 0}</span> },
                  { label: "Result", value: <PassBadge pass={v2} /> },
                ]}
              />
              <NoteLine note={latest.position_vs_deviation.note} />
            </div>
          </div>
          <NoteLine note={latest.note} />
          <p className="text-[12.5px] text-fg-subtle">A rho near 0 means position does not matter. Positive means later proposals score higher, negative means they score lower.</p>
        </>
      )}
    </Section>
  );
}
