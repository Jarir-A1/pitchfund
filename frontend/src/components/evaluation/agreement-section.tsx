"use client";

import { Save } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Meter, Stat, Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { Input } from "@/components/ui/field";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { api, errorMessage } from "@/lib/api";
import { num } from "@/lib/format";
import { useBlindMarking, useJudgingMutation, type EvaluationSummary } from "@/lib/queries/judging";
import { NoteLine, pText, Section, statText } from "./parts";

const key = (s: string, c: string) => `${s}:${c}`;

/** Landis and Koch's wording for kappa; the API sends it as `label`. */
export function AgreementSection({ cid, summary, readOnly = false }: { cid: string; summary: EvaluationSummary; readOnly?: boolean }) {
  const blind = useBlindMarking(cid);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const save = useJudgingMutation(
    cid,
    (marks: { submission_id: string; criterion_id: string; score: number }[]) => api.put(`/campaigns/${cid}/evaluation/marks`, { marks }),
    { success: "Your marks were saved.", also: [["evaluation", cid, "blind"]] },
  );
  const a = summary.agreement;
  const data = blind.data;
  const dirty = Object.keys(edits).length > 0;

  const valueOf = (sid: string, cid2: string, saved: number | undefined) => edits[key(sid, cid2)] ?? (saved === undefined ? "" : String(saved));

  function onSave() {
    if (!data) return;
    setError(null);
    const marks: { submission_id: string; criterion_id: string; score: number }[] = [];
    for (const [k, v] of Object.entries(edits)) {
      if (v.trim() === "") continue;
      const [sid, crit] = k.split(":");
      const max = data.criteria.find((c) => c.id === crit)?.max_score ?? 0;
      const n = Number(v);
      if (Number.isNaN(n) || n < 0 || n > max) {
        const label = data.submissions.find((s) => s.submission_id === sid)?.label ?? "a proposal";
        setError(`Check ${label}: scores must be between 0 and ${max} for that criterion.`);
        return;
      }
      marks.push({ submission_id: sid, criterion_id: crit, score: n });
    }
    if (marks.length === 0) return;
    save.mutate(marks, { onSuccess: () => setEdits({}), onError: (e) => setError(errorMessage(e)) });
  }

  return (
    <Section
      title="Agreement with a human marker"
      description="You mark the proposals blind: no AI scores and no team names. Then PitchFund compares your marks with the Judge."
    >
      {blind.isLoading ? (
        <Skeleton className="h-40 w-full" />
      ) : blind.isError || !data ? (
        <Notice tone="neutral">{blind.isError ? errorMessage(blind.error) : "Blind marking is not available yet."}</Notice>
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h3 className="text-[14px] font-semibold">Blind marking grid</h3>
            <span className="text-[13px] text-fg-muted">
              <span className="num">{data.marked_items}</span> of <span className="num">{data.total_items}</span> scores marked
            </span>
          </div>
          <Meter value={data.marked_items} max={Math.max(data.total_items, 1)} label="Blind marking progress" />
          {error && <Notice tone="danger">{error}</Notice>}
          <TableWrap className="rounded-[var(--r-lg)] border border-line">
            <Table>
              <caption className="sr-only">Enter your own score for each criterion of each proposal</caption>
              <thead>
                <tr>
                  <Th>Proposal</Th>
                  {data.criteria.map((c) => (
                    <Th key={c.id} numeric title={c.title}>
                      {c.code} <span className="font-normal normal-case">/ {c.max_score}</span>
                    </Th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.submissions.map((s) => (
                  <Tr key={s.submission_id}>
                    <Td className="min-w-[170px] align-top">
                      <div className="font-medium">{s.label}</div>
                      {s.word_count ? <div className="num text-[12px] text-fg-subtle">{num(s.word_count)} words</div> : null}
                      <details className="mt-1 text-[12.5px]">
                        <summary className="cursor-pointer text-link">Read proposal</summary>
                        <div className="mt-2 max-h-72 w-[min(70vw,560px)] overflow-y-auto whitespace-pre-wrap rounded-[var(--r)] border border-line bg-surface p-3 text-[13px] leading-relaxed text-fg-muted">{s.proposal_text}</div>
                      </details>
                    </Td>
                    {data.criteria.map((c) => {
                      const saved = s.marks.find((m) => m.criterion_id === c.id)?.score;
                      return (
                        <Td key={c.id} className="align-top">
                          <Input
                            aria-label={`${s.label}, ${c.code} ${c.title}, out of ${c.max_score}`}
                            type="number"
                            inputMode="decimal"
                            min={0}
                            max={c.max_score}
                            step="0.5"
                            className="num h-8 w-20 text-right"
                            value={valueOf(s.submission_id, c.id, saved)}
                            readOnly={readOnly}
                            disabled={readOnly}
                            onChange={(e) => setEdits((p) => ({ ...p, [key(s.submission_id, c.id)]: e.target.value }))}
                          />
                        </Td>
                      );
                    })}
                  </Tr>
                ))}
              </tbody>
            </Table>
          </TableWrap>
          {!readOnly && (
            <div className="flex justify-end">
              <Button icon={<Save />} loading={save.isPending} disabled={!dirty} onClick={onSave}>
                Save marks
              </Button>
            </div>
          )}
        </div>
      )}

      <div className="border-t border-line pt-5">
        <h3 className="mb-3 text-[14px] font-semibold">How closely you and the Judge agree</h3>
        {!a.available ? (
          <p className="text-[13.5px] text-fg-muted">{a.note ?? "Mark some proposals above to see agreement statistics."}</p>
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-4">
              <Stat size="sm" label="Overall kappa" value={statText(a.overall_kappa)} hint={a.overall_label} />
              <Stat size="sm" label="ICC" value={statText(a.icc)} hint="Agreement on scores" />
              <Stat size="sm" label="Ranking (Spearman)" value={statText(a.ranking)} hint={a.ranking.p_value !== null && a.ranking.p_value !== undefined ? `p ${pText(a.ranking.p_value)}` : "Same order of proposals"} />
              <Stat size="sm" label="Items compared" value={`${a.paired_items} of ${a.marked_items}`} hint="Marked by you and judged by AI" />
            </div>
            {a.criteria.length > 0 && (
              <TableWrap className="rounded-[var(--r-lg)] border border-line">
                <Table>
                  <caption className="sr-only">Agreement per criterion</caption>
                  <thead>
                    <tr>
                      <Th>Criterion</Th>
                      <Th numeric>Pairs</Th>
                      <Th numeric>Kappa</Th>
                      <Th>Strength of agreement</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {a.criteria.map((k) => (
                      <Tr key={k.criterion_id}>
                        <Td className="font-medium">{k.code}</Td>
                        <Td numeric>{k.pairs}</Td>
                        <Td numeric>{statText(k.kappa)}</Td>
                        <Td>
                          <Badge tone={/almost|substantial/i.test(k.label) ? "success" : /moderate/i.test(k.label) ? "info" : "neutral"}>{k.label}</Badge>
                        </Td>
                      </Tr>
                    ))}
                  </tbody>
                </Table>
              </TableWrap>
            )}
            <p className="text-[12.5px] text-fg-subtle">Labels follow Landis and Koch: below 0.20 slight, 0.21 to 0.40 fair, 0.41 to 0.60 moderate, 0.61 to 0.80 substantial, above 0.80 almost perfect.</p>
            <NoteLine note={a.note} />
          </div>
        )}
      </div>
    </Section>
  );
}
