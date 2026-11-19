"use client";

import { Play } from "lucide-react";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Button } from "@/components/ui/button";
import { Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { Field, Input } from "@/components/ui/field";
import { Badge } from "@/components/ui/badge";
import { Notice } from "@/components/ui/feedback";
import { num } from "@/lib/format";
import type { EvaluationSummary } from "@/lib/queries/judging";
import { announceNote, ChartSummary, NoteLine, PassBadge, pText, Section, StartProblem, StudyDate, statText, useStartStudy } from "./parts";

const SERIES_COLOURS = ["var(--primary)", "var(--ai)", "var(--funding)"];

export const AXIS = { fill: "var(--fg-muted)", fontSize: 12 };
export const TOOLTIP_STYLE = {
  background: "var(--surface)",
  border: "1px solid var(--line)",
  borderRadius: 6,
  fontSize: 12.5,
  color: "var(--fg)",
};

export function ConsistencySection({ cid, summary }: { cid: string; summary: EvaluationSummary }) {
  const [repeats, setRepeats] = useState("5");
  const start = useStartStudy<{ repeats: number }>(cid, "consistency", "The consistency study");
  const n = Number(repeats);
  const valid = Number.isInteger(n) && n >= 1 && n <= 10;
  const studies = [...summary.consistency].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const latest = studies[0];

  // Chart: mean SD of repeated scores, per criterion, one bar per temperature condition.
  const codes = latest ? Array.from(new Set(latest.conditions.flatMap((c) => c.criteria.map((k) => k.code)))) : [];
  const chartData = codes.map((code) => {
    const row: Record<string, string | number | null> = { code };
    latest?.conditions.forEach((c) => {
      row[c.label] = c.criteria.find((k) => k.code === code)?.mean_sd ?? null;
    });
    return row;
  });
  const worst = latest?.conditions.flatMap((c) => c.criteria.map((k) => ({ cond: c.label, code: k.code, sd: k.mean_sd }))).filter((x) => x.sd !== null).sort((a, b) => (b.sd ?? 0) - (a.sd ?? 0))[0];

  return (
    <Section
      title="Consistency"
      description="Judges the same proposals many times to see whether the scores stay put (NFR4)."
      failure="any proposal's score for a criterion moves by more than one rubric band between repeats."
      actions={
        <form
          className="flex items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (valid) start.mutate({ repeats: n }, { onSuccess: announceNote });
          }}
        >
          <Field label="Repeats per condition" htmlFor="repeats">
            <Input id="repeats" type="number" min={1} max={10} className="h-9 w-24" value={repeats} invalid={!valid} onChange={(e) => setRepeats(e.target.value)} />
          </Field>
          <Button type="submit" icon={<Play />} loading={start.isPending} disabled={!summary.can_start_studies || !valid}>
            Run study
          </Button>
        </form>
      }
    >
      <StartProblem summary={summary} />
      {!latest ? (
        <p className="text-[13.5px] text-fg-muted">No consistency study yet. The study runs the Judge at temperature 0.0 and 0.7, so it takes a few minutes.</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-[13px] text-fg-muted">
            <StudyDate at={latest.created_at} />
            <span>Model {latest.model}</span>
            {!latest.complete && <Badge tone="ai" live>Still running</Badge>}
          </div>
          {latest.note && <Notice tone="info">{latest.note}</Notice>}
          {latest.conditions.some((c) => !c.temperature_applied) && (
            <Notice tone="warning" title="Temperature is not supported by this model">
              Reasoning models ignore the temperature setting, so the two conditions are really the same condition run twice.
            </Notice>
          )}

          {chartData.length > 0 && (
            <div>
              <div role="img" aria-label="Bar chart of the mean standard deviation of repeated scores for each criterion">
                <ResponsiveContainer width="100%" height={240}>
                  <BarChart data={chartData} margin={{ top: 8, right: 8, bottom: 20, left: 0 }}>
                    <CartesianGrid stroke="var(--line)" vertical={false} />
                    <XAxis dataKey="code" tick={AXIS} stroke="var(--line-strong)" label={{ value: "Criterion", position: "insideBottom", offset: -12, fill: "var(--fg-subtle)", fontSize: 12 }} />
                    <YAxis tick={AXIS} stroke="var(--line-strong)" width={44} label={{ value: "Mean SD (points)", angle: -90, position: "insideLeft", fill: "var(--fg-subtle)", fontSize: 12 }} />
                    <Tooltip contentStyle={TOOLTIP_STYLE} cursor={{ fill: "var(--surface-3)" }} formatter={(v) => (typeof v === "number" ? num(v, 2) : String(v))} />
                    <Legend wrapperStyle={{ fontSize: 12.5 }} />
                    {latest.conditions.map((c, i) => (
                      <Bar key={c.label} dataKey={c.label} fill={SERIES_COLOURS[i % SERIES_COLOURS.length]} radius={[3, 3, 0, 0]} maxBarSize={28} />
                    ))}
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <ChartSummary>
                {worst
                  ? `The least stable criterion is ${worst.code} under ${worst.cond}, where repeated scores differ by about ${num(worst.sd, 2)} points on average. Smaller bars mean steadier scores.`
                  : "There are not enough repeated scores to measure spread yet."}
              </ChartSummary>
            </div>
          )}

          {latest.conditions.map((cond) => (
            <div key={cond.label} className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-[14px] font-semibold">{cond.label}</h3>
                <span className="text-[12.5px] text-fg-muted">
                  {cond.temperature === null ? "default temperature" : `temperature ${cond.temperature}`}, {cond.completed_runs} completed runs
                </span>
                <PassBadge pass={cond.failing_criteria.length === 0 && cond.criteria.length > 0} passLabel="Meets NFR4" failLabel={`Fails on ${cond.failing_criteria.join(", ")}`} />
              </div>
              <TableWrap className="rounded-[var(--r-lg)] border border-line">
                <Table>
                  <caption className="sr-only">Consistency per criterion for {cond.label}</caption>
                  <thead>
                    <tr>
                      <Th>Criterion</Th>
                      <Th numeric>Proposals</Th>
                      <Th numeric>Mean SD</Th>
                      <Th numeric>Varied more than one band</Th>
                      <Th numeric>ICC</Th>
                      <Th>Result</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {cond.criteria.map((k) => (
                      <Tr key={k.criterion_id}>
                        <Td>
                          <span className="font-medium">{k.code}</span> <span className="text-fg-muted">{k.title}</span>
                        </Td>
                        <Td numeric>{k.items}</Td>
                        <Td numeric>{k.mean_sd === null ? "—" : num(k.mean_sd, 2)}</Td>
                        <Td numeric>{k.share_beyond_one_band === null ? "—" : `${num(k.share_beyond_one_band * 100)}%`}</Td>
                        <Td numeric title={k.icc.note ?? undefined}>
                          {statText(k.icc)}
                        </Td>
                        <Td>
                          <PassBadge pass={k.passes_nfr4} />
                        </Td>
                      </Tr>
                    ))}
                  </tbody>
                </Table>
              </TableWrap>
              <NoteLine note={cond.criteria.find((k) => k.icc.note)?.icc.note} />
            </div>
          ))}
          {studies.length > 1 && <p className="text-[12.5px] text-fg-subtle">Showing the latest of {studies.length} consistency studies.</p>}
        </>
      )}
    </Section>
  );
}

export { pText };
