import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { num } from "@/lib/format";
import type { JudgingOverview } from "@/lib/queries/judging";
import { sortProposals } from "./results-table";

/**
 * "Where each score came from": one stacked bar per team, rubric part and funding part,
 * with the numbers printed beside it so the bars never carry the meaning alone.
 */
export function ScoreComposition({ overview }: { overview: JudgingOverview }) {
  const graded = overview.scoring_mode === "graded";
  const rows = sortProposals(overview.proposals).filter((r) => r.composite_score !== null);
  if (rows.length === 0) return null;
  const rw = graded ? overview.rubric_weight : 1;
  const fw = graded ? overview.funding_weight : 0;

  return (
    <Card>
      <CardHeader
        title="Where each score came from"
        description={
          graded
            ? `The composite is ${num(rw * 100)}% rubric and ${num(fw * 100)}% funding. Each bar shows how many of the 100 points came from each part.`
            : "Funding does not change the grade in this campaign. The composite is the rubric score only. Funding decides the separate funding prize."
        }
      />
      <CardBody className="space-y-3.5">
        <ul className="flex flex-wrap gap-x-5 gap-y-1 text-[12.5px] text-fg-muted" aria-label="Legend">
          <li className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-[2px] bg-primary" aria-hidden /> Rubric score
          </li>
          {graded && (
            <li className="flex items-center gap-1.5">
              <span className="size-2.5 rounded-[2px] bg-funding" aria-hidden /> Funding signal
            </li>
          )}
        </ul>
        <ul className="space-y-3">
          {rows.map((r) => {
            const rubric = rw * (r.r_norm ?? 0) * 100;
            const funding = fw * (r.f_norm ?? 0) * 100;
            return (
              <li key={r.team_id} className="grid grid-cols-[88px_minmax(0,1fr)] items-center gap-x-3 gap-y-1 sm:grid-cols-[130px_minmax(0,1fr)_170px]">
                <span className="truncate text-[13px] font-medium" title={r.team_name}>
                  {r.team_name}
                </span>
                <div
                  className="flex h-3.5 overflow-hidden rounded-[3px] bg-surface-3"
                  role="img"
                  aria-label={`${r.team_name}: rubric ${num(rubric, 1)} points${graded ? `, funding ${num(funding, 1)} points` : ""}`}
                >
                  <div className="h-full bg-primary" style={{ width: `${Math.min(rubric, 100)}%` }} />
                  {graded && <div className="h-full bg-funding" style={{ width: `${Math.min(funding, 100 - Math.min(rubric, 100))}%` }} />}
                </div>
                <span className="num col-span-2 text-[12.5px] text-fg-muted sm:col-span-1 sm:text-right">
                  {num(rubric, 1)}
                  {graded && ` + ${num(funding, 1)}`} = <strong className="font-semibold text-fg">{num(rubric + funding, 1)}</strong>
                </span>
              </li>
            );
          })}
        </ul>
      </CardBody>
    </Card>
  );
}
