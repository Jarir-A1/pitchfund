"use client";

import Link from "next/link";
import { ChevronRight } from "lucide-react";
import { toast } from "sonner";
import { AwardBadge, Badge } from "@/components/ui/badge";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { Select } from "@/components/ui/field";
import { TeamMark } from "@/components/ui/identity";
import { money, num } from "@/lib/format";
import { AWARD_OPTIONS, judgingApi, useJudgingMutation, type AwardLabel, type ProposalRow } from "@/lib/queries/judging";

export function sortProposals(rows: ProposalRow[]): ProposalRow[] {
  return [...rows].sort((a, b) => {
    const ra = a.final_rank ?? a.ai_proposed_rank ?? 999;
    const rb = b.final_rank ?? b.ai_proposed_rank ?? 999;
    if (ra !== rb) return ra - rb;
    return (b.composite_score ?? -1) - (a.composite_score ?? -1);
  });
}

function CompleteBadge({ row }: { row: ProposalRow }) {
  if (row.no_submission) return <Badge tone="danger">No proposal</Badge>;
  if (row.escalations > 0) return <Badge tone="warning">{row.escalations} to mark</Badge>;
  if (!row.is_complete) return <Badge tone="warning">Incomplete</Badge>;
  return <Badge tone="success">Complete</Badge>;
}

export function ResultsTable({
  campaignId,
  rows,
  editable,
  scoringMode,
}: {
  campaignId: string;
  rows: ProposalRow[];
  editable: boolean;
  scoringMode: string;
}) {
  const sorted = sortProposals(rows);
  const setAward = useJudgingMutation(
    campaignId,
    (v: { row: ProposalRow; award: AwardLabel | null }) =>
      judgingApi.setAward(campaignId, v.row.team_id, { final_award: v.award, adjustment_note: v.row.adjustment_note }),
    { success: "Award updated." },
  );
  const options = AWARD_OPTIONS.filter((o) => o.value !== "funding_prize" || scoringMode === "separate_prize");
  const holder = (award: string) => rows.find((r) => r.final_award === award);

  return (
    <Card>
      <CardHeader
        title="Results"
        description={
          editable
            ? "The AI proposes awards from the scores. You decide the final award. Moving an award to another team takes it from its current holder."
            : "Proposed and final awards for every team."
        }
      />
      <CardBody className="p-0">
        <TableWrap>
          <Table>
            <caption className="sr-only">Teams ranked by composite score with proposed and final awards</caption>
            <thead>
              <tr>
                <Th numeric className="w-12">
                  Rank
                </Th>
                <Th>Team</Th>
                <Th numeric>Rubric</Th>
                <Th numeric>Funding</Th>
                <Th numeric>Composite</Th>
                <Th>AI proposed</Th>
                <Th>Final award</Th>
                <Th>Status</Th>
                <Th>
                  <span className="sr-only">Review</span>
                </Th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((row) => {
                const href = `/lecturer/campaigns/${campaignId}/judging/${row.team_id}`;
                return (
                  <Tr key={row.team_id}>
                    <Td numeric className="text-fg-muted">
                      {row.final_rank ?? row.ai_proposed_rank ?? "—"}
                    </Td>
                    <Td>
                      <Link href={href} className="inline-flex items-center gap-2.5 font-medium text-fg hover:text-link">
                        <TeamMark name={row.team_name} code={row.team_code} size="sm" />
                        <span>
                          {row.team_name}
                          <span className="ml-1.5 text-[12px] font-normal text-fg-subtle">{row.team_code}</span>
                        </span>
                      </Link>
                    </Td>
                    <Td numeric>{row.rubric_score === null ? "—" : num(row.rubric_score, 1)}</Td>
                    <Td numeric>{money(row.funding_total)}</Td>
                    <Td numeric className="font-medium">
                      {row.composite_score === null ? "—" : num(row.composite_score * 100, 1)}
                    </Td>
                    <Td>
                      <div className="flex flex-wrap gap-1">
                        <AwardBadge award={row.ai_proposed_award} />
                        {row.funding_prize_rank === 1 && row.ai_proposed_award !== "funding_prize" && <AwardBadge award="funding_prize" />}
                      </div>
                    </Td>
                    <Td>
                      {editable ? (
                        <Select
                          aria-label={`Final award for ${row.team_name}`}
                          className="h-8 w-[150px] text-[13px]"
                          value={row.final_award ?? ""}
                          disabled={setAward.isPending}
                          onChange={(e) => {
                            const award = (e.target.value || null) as AwardLabel | null;
                            const current = award ? holder(award) : undefined;
                            setAward.mutate(
                              { row, award },
                              {
                                onSuccess: () => {
                                  if (current && current.team_id !== row.team_id) {
                                    toast.message(`${current.team_name} no longer holds this award.`);
                                  }
                                },
                              },
                            );
                          }}
                        >
                          <option value="">No award</option>
                          {options.map((o) => (
                            <option key={o.value} value={o.value}>
                              {o.label}
                            </option>
                          ))}
                        </Select>
                      ) : (
                        <AwardBadge award={row.final_award} />
                      )}
                    </Td>
                    <Td>
                      <CompleteBadge row={row} />
                    </Td>
                    <Td className="text-right">
                      <Link href={href} className="inline-flex items-center gap-0.5 text-[13px] font-medium text-link hover:underline" aria-label={`Review ${row.team_name}`}>
                        Review
                        <ChevronRight className="size-3.5" aria-hidden />
                      </Link>
                    </Td>
                  </Tr>
                );
              })}
            </tbody>
          </Table>
        </TableWrap>
      </CardBody>
    </Card>
  );
}
