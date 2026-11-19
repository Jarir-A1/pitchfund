import { Badge } from "@/components/ui/badge";
import { Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { Notice } from "@/components/ui/feedback";
import { money, num } from "@/lib/format";
import type { EvaluationSummary } from "@/lib/queries/judging";
import { NoteLine, pText, Section, statText } from "./parts";

const DIM: Record<string, string> = { language: "Language background", residency: "Residency" };
const GROUP: Record<string, string> = {
  english_first: "English first language",
  english_additional: "English additional language",
  domestic: "Domestic",
  international: "International",
  undeclared: "Not declared",
};
const g = (v: string) => GROUP[v] ?? v.replace(/_/g, " ");

export function FairnessSection({ summary }: { summary: EvaluationSummary }) {
  const f = summary.fairness;
  return (
    <Section
      title="Fairness"
      description="Compares average scores and funding between groups of teams, using only the background students chose to share."
    >
      <Notice tone="info" title="Groups are never small enough to identify anyone">
        A comparison appears only when each group has at least {f.min_group_teams} teams. Otherwise it says there is not enough data.
      </Notice>
      <TableWrap className="rounded-[var(--r-lg)] border border-line">
        <Table>
          <caption className="sr-only">Mean rubric score and mean funding per group of teams</caption>
          <thead>
            <tr>
              <Th>Measure</Th>
              <Th>Group</Th>
              <Th numeric>Teams</Th>
              <Th numeric>Mean rubric score</Th>
              <Th numeric>Mean funding</Th>
            </tr>
          </thead>
          <tbody>
            {f.groups.map((r) => (
              <Tr key={`${r.dimension}-${r.group}`}>
                <Td className="text-fg-muted">{DIM[r.dimension]}</Td>
                <Td className="font-medium">{g(r.group)}</Td>
                <Td numeric>{r.teams}</Td>
                <Td numeric>{r.mean_rubric_score === null ? "—" : num(r.mean_rubric_score, 1)}</Td>
                <Td numeric>{r.mean_funding === null ? "—" : money(r.mean_funding)}</Td>
              </Tr>
            ))}
          </tbody>
        </Table>
      </TableWrap>

      <div>
        <h3 className="mb-2 text-[14px] font-semibold">Group comparisons</h3>
        <TableWrap className="rounded-[var(--r-lg)] border border-line">
          <Table>
            <caption className="sr-only">Effect size and significance between groups</caption>
            <thead>
              <tr>
                <Th>Comparison</Th>
                <Th numeric>Rubric d</Th>
                <Th numeric>Rubric p</Th>
                <Th numeric>Funding d</Th>
                <Th numeric>Funding p</Th>
                <Th>Result</Th>
              </tr>
            </thead>
            <tbody>
              {f.comparisons.map((c) => {
                const insufficient = c.rubric_cohens_d.value === null && c.funding_cohens_d.value === null;
                return (
                  <Tr key={`${c.dimension}-${c.group_a}-${c.group_b}`}>
                    <Td>
                      <div className="font-medium">
                        {g(c.group_a)} and {g(c.group_b)}
                      </div>
                      <div className="text-[12px] text-fg-subtle">{DIM[c.dimension]}</div>
                    </Td>
                    <Td numeric>{statText(c.rubric_cohens_d)}</Td>
                    <Td numeric>{pText(c.rubric_mann_whitney.p_value)}</Td>
                    <Td numeric>{statText(c.funding_cohens_d)}</Td>
                    <Td numeric>{pText(c.funding_mann_whitney.p_value)}</Td>
                    <Td>
                      {insufficient ? (
                        <Badge title={c.note ?? undefined}>Insufficient data</Badge>
                      ) : (
                        <Badge tone={(c.rubric_mann_whitney.p_value ?? 1) < 0.05 || (c.funding_mann_whitney.p_value ?? 1) < 0.05 ? "warning" : "success"}>
                          {(c.rubric_mann_whitney.p_value ?? 1) < 0.05 || (c.funding_mann_whitney.p_value ?? 1) < 0.05 ? "Difference found" : "No clear difference"}
                        </Badge>
                      )}
                    </Td>
                  </Tr>
                );
              })}
            </tbody>
          </Table>
        </TableWrap>
        <div className="mt-2 space-y-1">
          {f.comparisons.filter((c) => c.note).map((c) => (
            <NoteLine key={`${c.group_a}-${c.group_b}`} note={c.note} />
          ))}
        </div>
      </div>
      <p className="text-[12.5px] text-fg-subtle">Cohen&apos;s d is the size of the gap in standard deviations. About 0.2 is small, 0.5 medium and 0.8 large.</p>
      <NoteLine note={f.note} />
    </Section>
  );
}
