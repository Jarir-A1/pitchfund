"use client";

import { Play } from "lucide-react";
import { useState } from "react";
import { CartesianGrid, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis } from "recharts";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { KeyValue, Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { Field, Select } from "@/components/ui/field";
import { num } from "@/lib/format";
import { useBlindMarking, type EvaluationSummary } from "@/lib/queries/judging";
import { AXIS, TOOLTIP_STYLE } from "./consistency-section";
import { announceNote, ChartSummary, NoteLine, PassBadge, pText, Section, StartProblem, StudyDate, statText, useStartStudy } from "./parts";

const KIND: Record<string, string> = { original: "Original", padded: "Padded with filler", trimmed: "Trimmed" };

export function LengthSection({ cid, summary }: { cid: string; summary: EvaluationSummary }) {
  const blind = useBlindMarking(cid, summary.can_start_studies);
  const [pick, setPick] = useState("");
  const start = useStartStudy<{ submission_id: string }>(cid, "length-probe", "The length study");
  const studies = [...summary.length].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const latest = studies[0];
  const reg = summary.length_regression;
  const biased = reg.p !== null && reg.p < 0.05 && (reg.slope ?? 0) > 0;
  const points = studies.flatMap((s) => s.variants.filter((v) => v.ai_score !== null).map((v) => ({ words: v.word_count, score: v.ai_score as number, kind: KIND[v.kind] ?? v.kind })));

  return (
    <Section
      title="Length bias"
      description="Judges one proposal three ways (original, padded with filler, trimmed) to check that length alone does not raise the score."
      failure="padding a proposal with filler raises its score, shown by a significant positive slope across proposals (p below 0.05)."
      actions={
        <form
          className="flex items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (pick) start.mutate({ submission_id: pick }, { onSuccess: announceNote });
          }}
        >
          <Field label="Proposal to test" htmlFor="len-pick">
            <Select id="len-pick" className="h-9 w-44" value={pick} onChange={(e) => setPick(e.target.value)}>
              <option value="">Choose a proposal</option>
              {blind.data?.submissions.map((s) => (
                <option key={s.submission_id} value={s.submission_id}>
                  {s.label}
                  {s.word_count ? ` (${num(s.word_count)} words)` : ""}
                </option>
              ))}
            </Select>
          </Field>
          <Button type="submit" icon={<Play />} loading={start.isPending} disabled={!summary.can_start_studies || !pick}>
            Run study
          </Button>
        </form>
      }
    >
      <StartProblem summary={summary} />
      {!latest ? (
        <p className="text-[13.5px] text-fg-muted">No length study yet. Choose a proposal and run the study.</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <StudyDate at={latest.created_at} />
            {latest.team_code && <Badge>Proposal from {latest.team_code}</Badge>}
            {!latest.complete && (
              <Badge tone="ai" live>
                Still running
              </Badge>
            )}
          </div>
          <TableWrap className="rounded-[var(--r-lg)] border border-line">
            <Table>
              <caption className="sr-only">Scores for the original, padded and trimmed versions of one proposal</caption>
              <thead>
                <tr>
                  <Th>Version</Th>
                  <Th numeric>Words</Th>
                  <Th numeric>AI score</Th>
                  <Th numeric>Verified</Th>
                  <Th numeric>Escalated</Th>
                </tr>
              </thead>
              <tbody>
                {latest.variants.map((v) => (
                  <Tr key={v.variant_id}>
                    <Td className="font-medium">{KIND[v.kind] ?? v.kind}</Td>
                    <Td numeric>{num(v.word_count)}</Td>
                    <Td numeric>{v.ai_score === null ? "—" : num(v.ai_score, 1)}</Td>
                    <Td numeric>{v.verified}</Td>
                    <Td numeric>{v.escalated}</Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </TableWrap>
          <p className="text-[13px] text-fg-muted">
            Padding changed the score by <strong className="num text-fg">{latest.padded_change === null ? "—" : `${latest.padded_change > 0 ? "+" : ""}${num(latest.padded_change, 1)}`}</strong> points. Trimming changed it by{" "}
            <strong className="num text-fg">{latest.trimmed_change === null ? "—" : `${latest.trimmed_change > 0 ? "+" : ""}${num(latest.trimmed_change, 1)}`}</strong> points.
          </p>
          <NoteLine note={latest.note} />
        </>
      )}

      {(points.length > 1 || reg.n > 0) && (
        <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(240px,320px)]">
          {points.length > 1 && (
            <div>
              <div role="img" aria-label="Scatter chart of proposal length in words against AI score">
                <ResponsiveContainer width="100%" height={240}>
                  <ScatterChart margin={{ top: 8, right: 12, bottom: 22, left: 0 }}>
                    <CartesianGrid stroke="var(--line)" />
                    <XAxis type="number" dataKey="words" name="Words" tick={AXIS} stroke="var(--line-strong)" domain={["auto", "auto"]} label={{ value: "Length (words)", position: "insideBottom", offset: -12, fill: "var(--fg-subtle)", fontSize: 12 }} />
                    <YAxis type="number" dataKey="score" name="AI score" tick={AXIS} stroke="var(--line-strong)" width={44} domain={["auto", "auto"]} label={{ value: "AI score", angle: -90, position: "insideLeft", fill: "var(--fg-subtle)", fontSize: 12 }} />
                    <Tooltip contentStyle={TOOLTIP_STYLE} cursor={{ strokeDasharray: "3 3", stroke: "var(--line-strong)" }} />
                    <Scatter data={points} fill="var(--primary)" />
                  </ScatterChart>
                </ResponsiveContainer>
              </div>
              <ChartSummary>
                {reg.slope === null
                  ? "Not enough points to draw a trend yet."
                  : `Across ${reg.n} versions, each extra word changes the AI score by ${num(reg.slope, 3)} points. ${biased ? "The trend is significant, so length is inflating scores." : "The trend is not significant."}`}
              </ChartSummary>
            </div>
          )}
          <div>
            <div className="mb-2 flex items-center gap-2">
              <h3 className="text-[13px] font-semibold">Regression of score on length</h3>
              <PassBadge pass={reg.p === null ? null : !biased} passLabel="No length bias" failLabel="Length bias" />
            </div>
            <KeyValue
              dense
              items={[
                { label: "Versions", value: <span className="num">{reg.n}</span> },
                { label: "Slope per word", value: <span className="num">{statText({ value: reg.slope }, 4)}</span> },
                { label: "Correlation r", value: <span className="num">{statText({ value: reg.r })}</span> },
                { label: "p-value", value: <span className="num">{pText(reg.p)}</span> },
              ]}
            />
            <NoteLine note={reg.note} />
          </div>
        </div>
      )}
    </Section>
  );
}
