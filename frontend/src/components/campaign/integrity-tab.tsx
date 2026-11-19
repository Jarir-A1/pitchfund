"use client";

import { EyeOff, Repeat2, RefreshCw, ShieldCheck, TextCursorInput, Wallet } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Meter, Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { EmptyState, Notice } from "@/components/ui/feedback";
import { money, num, relative } from "@/lib/format";
import { useIntegrity, type CampaignDetail } from "@/lib/queries/campaign";
import { PanelSkeleton, QueryError } from "./common";
import { FlowGraph } from "./flow-graph";

export function IntegrityTab({ campaign }: { campaign: CampaignDetail }) {
  const q = useIntegrity(campaign.id);
  if (q.isPending) return <PanelSkeleton rows={5} />;
  if (q.isError) return <QueryError error={q.error} onRetry={() => q.refetch()} />;
  const r = q.data;
  const w = r.wallets;

  return (
    <div className="space-y-5">
      <Notice
        tone={r.items_to_review > 0 ? "warning" : "success"}
        icon={r.items_to_review > 0 ? undefined : ShieldCheck}
        title={r.items_to_review > 0 ? `${r.items_to_review} ${r.items_to_review === 1 ? "thing" : "things"} to review before you publish` : "Nothing to review right now"}
        action={
          <Button size="sm" variant="secondary" icon={<RefreshCw />} onClick={() => q.refetch()} loading={q.isFetching}>
            Refresh
          </Button>
        }
      >
        <ul className="list-disc space-y-0.5 pl-5">
          {r.summary.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ul>
        <p className="mt-2 text-[12px] opacity-80">Checked {relative(r.generated_at)}. You acknowledge this report when you confirm awards.</p>
      </Notice>

      {/* Reciprocity */}
      <Card>
        <CardHeader title="Reciprocal funding" description={r.reciprocity.explanation} icon={<Repeat2 className="size-4 text-fg-subtle" aria-hidden />} actions={<Badge tone={r.reciprocity.flagged_count ? "danger" : "success"}>{r.reciprocity.flagged_count} flagged</Badge>} />
        <div className="grid gap-0 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
          <CardBody className="border-b border-line lg:border-b-0 lg:border-r">
            {r.graph.nodes.length < 2 ? <EmptyState compact title="Not enough teams to draw a graph">Form at least two teams.</EmptyState> : <FlowGraph graph={r.graph} />}
          </CardBody>
          <div className="min-w-0">
            {r.reciprocity.pairs.length === 0 ? (
              <EmptyState compact title="No pairs to compare">Pairs appear once teams have invested in each other.</EmptyState>
            ) : (
              <TableWrap>
                <Table>
                  <thead>
                    <tr>
                      <Th>Pair</Th>
                      <Th numeric>A to B</Th>
                      <Th numeric>B to A</Th>
                      <Th numeric>Symmetry</Th>
                      <Th>Result</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {r.reciprocity.pairs.map((p) => (
                      <Tr key={`${p.team_a.team_id}-${p.team_b.team_id}`} className={p.flagged ? "bg-danger-soft/50" : undefined}>
                        <Td>
                          <div className="font-medium">{p.team_a.name}</div>
                          <div className="text-fg-muted">{p.team_b.name}</div>
                        </Td>
                        <Td numeric>{money(p.a_to_b)}</Td>
                        <Td numeric>{money(p.b_to_a)}</Td>
                        <Td numeric>{Math.round(p.symmetry * 100)}%</Td>
                        <Td>{p.flagged ? <Badge tone="danger">Review</Badge> : <Badge tone="neutral">Normal</Badge>}</Td>
                      </Tr>
                    ))}
                  </tbody>
                </Table>
                <ul className="space-y-2 border-t border-line px-4 py-3 text-[12.5px] text-fg-muted sm:px-5">
                  {r.reciprocity.pairs
                    .filter((p) => p.flagged)
                    .map((p) => (
                      <li key={`${p.team_a.team_id}-${p.team_b.team_id}-why`}>{p.explanation}</li>
                    ))}
                  <li className="text-fg-subtle">
                    A pair is flagged when the flows are at least {Math.round(r.reciprocity.thresholds.min_symmetry * 100)}% symmetric and the smaller flow is at least {Math.round(r.reciprocity.thresholds.min_share * 100)}% of what the smaller team invested.
                  </li>
                </ul>
              </TableWrap>
            )}
          </div>
        </div>
      </Card>

      {/* Sanitisation */}
      <Card>
        <CardHeader
          title="Text removed before the AI read it"
          description="Hidden text and instruction-like text in a proposal is removed first. It can never count as evidence."
          icon={<EyeOff className="size-4 text-fg-subtle" aria-hidden />}
          actions={<Badge tone={r.sanitisation.length ? "warning" : "success"}>{r.sanitisation.length} {r.sanitisation.length === 1 ? "submission" : "submissions"}</Badge>}
        />
        {r.sanitisation.length === 0 ? (
          <EmptyState compact icon={ShieldCheck} title="Nothing was removed">Every current submission was clean.</EmptyState>
        ) : (
          <ul className="divide-y divide-line">
            {r.sanitisation.map((s) => (
              <li key={s.submission_id} className="space-y-3 px-4 py-4 sm:px-5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{s.team.name}</span>
                  <span className="text-[12.5px] text-fg-subtle">{s.team.code}, version {s.version_no}</span>
                  {s.hidden_text_removed > 0 && <Badge tone="warning">{num(s.hidden_text_removed)} characters of hidden text removed</Badge>}
                  {s.injection_spans > 0 && <Badge tone="danger">{s.injection_spans} instruction-like {s.injection_spans === 1 ? "passage" : "passages"} removed</Badge>}
                  {s.hidden_reasons.map((reason) => (
                    <Badge key={reason} tone="outline">{reason.replace(/_/g, " ")}</Badge>
                  ))}
                </div>
                <p className="text-[13px] text-fg-muted">{s.explanation}</p>
                {s.samples.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">What was removed</div>
                    {s.samples.map((t, i) => (
                      <blockquote key={i} className="quote rounded-r-[var(--r)] border-l-[3px] border-l-danger bg-surface-2 py-2 pl-3 pr-3 text-[13.5px]">
                        {t}
                      </blockquote>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>

      {/* Stuffing */}
      <Card>
        <CardHeader
          title="Keyword stuffing"
          description={r.stuffing.explanation}
          icon={<TextCursorInput className="size-4 text-fg-subtle" aria-hidden />}
          actions={r.stuffing.run_id ? <Badge tone={r.stuffing.flags.length ? "warning" : "success"}>{r.stuffing.flags.length} flagged</Badge> : <Badge>No judging run yet</Badge>}
        />
        {!r.stuffing.run_id ? (
          <EmptyState compact title="Checked after the AI Judge runs">Evidence is checked for repeated rubric words once there is an official judging run.</EmptyState>
        ) : r.stuffing.flags.length === 0 ? (
          <EmptyState compact icon={ShieldCheck} title="No stuffing found">{r.stuffing.run_is_stale ? "This is from an out-of-date run. Run the AI Judge again for a fresh check." : "The cited evidence reads naturally."}</EmptyState>
        ) : (
          <TableWrap>
            <Table>
              <thead>
                <tr>
                  <Th>Team</Th>
                  <Th>Criterion</Th>
                  <Th numeric>Score</Th>
                  <Th>Why it was flagged</Th>
                </tr>
              </thead>
              <tbody>
                {r.stuffing.flags.map((f) => (
                  <Tr key={f.score_id}>
                    <Td className="align-top font-medium">{f.team.name}</Td>
                    <Td className="align-top">{f.criterion_code} {f.criterion_title}</Td>
                    <Td numeric className="align-top">{f.score ?? "—"}/{f.max_score}</Td>
                    <Td className="max-w-[420px] align-top">
                      <div className="flex flex-wrap gap-1">{f.flags.map((x) => <Badge key={x} tone="warning">{x.replace(/_/g, " ")}</Badge>)}</div>
                      <p className="mt-1.5 text-[12.5px] text-fg-muted">{f.explanation}</p>
                      {f.proposal_quote && <blockquote className="quote mt-2 line-clamp-3 text-[13px]">{f.proposal_quote}</blockquote>}
                    </Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </TableWrap>
        )}
      </Card>

      {/* Wallets */}
      <Card>
        <CardHeader title="Wallet completion" description={w.explanation} icon={<Wallet className="size-4 text-fg-subtle" aria-hidden />} />
        <CardBody className="grid gap-6 sm:grid-cols-2">
          {([["Students", w.students], ["Investors", w.investors]] as const).map(([label, k]) => (
            <div key={label}>
              <div className="mb-1.5 flex justify-between text-[13px]">
                <span className="font-medium">{label}</span>
                <span className="num text-fg-muted">{k.complete} of {k.wallets} complete ({Math.round(k.completion_rate * 100)}%)</span>
              </div>
              <Meter value={k.complete} max={Math.max(k.wallets, 1)} tone="funding" label={`${label} wallets complete`} />
              <div className="mt-1 text-[12px] text-fg-subtle">{k.active} active. Needs {k.min_required} different teams backed.</div>
            </div>
          ))}
          <div className="text-[13px] text-fg-muted sm:col-span-2">
            {w.exclude_incomplete_wallets
              ? w.excluded_wallets > 0
                ? `${w.excluded_wallets} incomplete ${w.excluded_wallets === 1 ? "wallet is" : "wallets are"} left out of scoring, which removes ${money(w.excluded_amount)} from the funding signal.`
                : "Incomplete wallets are left out of scoring, and every wallet is complete, so nothing is excluded."
              : "Incomplete wallets still count towards scoring."}
          </div>
        </CardBody>
      </Card>

      {r.low_visibility_teams.length > 0 && (
        <Card>
          <CardHeader title="Low-visibility teams" description="These teams asked to be hidden from external investors." />
          <ul className="divide-y divide-line">
            {r.low_visibility_teams.map((t) => (
              <li key={t.team.team_id} className="px-4 py-3 text-[13.5px] sm:px-5">
                <span className="font-medium">{t.team.name}</span>
                <span className="text-fg-muted">{t.reason ? `: ${t.reason}` : ""}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
