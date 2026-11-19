"use client";

import { Archive, Award as AwardIcon, Coins, Hourglass, MessageSquareWarning, Printer, ShieldCheck, Trophy } from "lucide-react";
import Link from "next/link";
import { Crumbs } from "@/components/shell/crumbs";
import { AwardBadge, Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { Stat, StatRow, Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { EmptyState, Notice, Skeleton } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { QuoteBlock } from "@/components/ui/quote";
import { errorMessage, isApiError } from "@/lib/api";
import { date, money, num, score } from "@/lib/format";
import { base, useCampaign, useResults, type Award, type ResultsOut, type Role, type Scorecard } from "@/lib/queries/participant";
import { cn, pluralize } from "@/lib/utils";

type Podium = ResultsOut["podium"][number];

function PodiumStep({ entry, place, tall }: { entry?: Podium; place: "1st" | "2nd" | "3rd"; tall: string }) {
  const tone = { "1st": "bg-award-soft border-award-line", "2nd": "bg-silver-soft border-line", "3rd": "bg-bronze-soft border-line" }[place];
  return (
    <div className="flex flex-col justify-end">
      <div className="mb-2 px-1 text-center">
        {entry ? (
          <>
            <div className="truncate text-[14px] font-semibold">{entry.display_name}</div>
            <div className="mt-1 flex flex-wrap items-center justify-center gap-1.5">
              {entry.is_own_team && <Badge tone="primary">Your team</Badge>}
            </div>
            {entry.funding_total !== null && <div className="num mt-1 text-[12.5px] text-funding">{money(entry.funding_total)} raised</div>}
          </>
        ) : (
          <div className="text-[13px] text-fg-subtle">Not awarded</div>
        )}
      </div>
      <div className={cn("flex items-start justify-center rounded-t-[var(--r-lg)] border border-b-0 pt-3", tone, tall)}>
        <AwardBadge award={place} />
      </div>
    </div>
  );
}

function PodiumCard({ data }: { data: ResultsOut }) {
  const by = (a: Award) => data.podium.find((p) => p.award === a);
  const prize = by("funding_prize");
  return (
    <Card>
      <CardHeader
        title="The podium"
        description={data.published_at ? `Published ${date(data.published_at)}` : undefined}
        icon={<IconTile tone="award"><Trophy /></IconTile>}
      />
      <CardBody className="space-y-5">
        <div className="mx-auto grid max-w-[640px] grid-cols-3 items-end gap-3" role="list" aria-label="Winners">
          <div role="listitem"><PodiumStep entry={by("2nd")} place="2nd" tall="h-20" /></div>
          <div role="listitem"><PodiumStep entry={by("1st")} place="1st" tall="h-28" /></div>
          <div role="listitem"><PodiumStep entry={by("3rd")} place="3rd" tall="h-14" /></div>
        </div>
        {prize && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--r-lg)] border border-funding-line bg-funding-soft px-4 py-3">
            <div className="flex items-center gap-3">
              <Coins className="size-5 text-funding" aria-hidden />
              <div>
                <div className="text-[12px] font-medium uppercase tracking-[0.04em] text-funding">Funding prize</div>
                <div className="text-[15px] font-semibold">{prize.display_name}</div>
              </div>
            </div>
            <div className="flex items-center gap-2">
              {prize.is_own_team && <Badge tone="primary">Your team</Badge>}
              {prize.funding_total !== null && <span className="num text-[13.5px] font-medium text-funding">{money(prize.funding_total)} raised</span>}
            </div>
          </div>
        )}
      </CardBody>
    </Card>
  );
}

function OwnScorecard({ own, total, lecturer }: { own: NonNullable<ResultsOut["own_team"]>; total: number; lecturer?: string }) {
  const card: Scorecard | null = own.scorecard;
  return (
    <Card>
      <CardHeader
        title={`Your scorecard: ${own.team_name}`}
        description="Every score quotes the rubric line and the passage in your own proposal."
        icon={<IconTile tone="ai"><ShieldCheck /></IconTile>}
        actions={<AwardBadge award={own.award} />}
      />
      <CardBody className="space-y-5">
        <StatRow>
          <Stat label="Your rank" value={own.rank ? `${own.rank} of ${total}` : "Not shown"} tone="award" />
          {card && <Stat label="Rubric score" value={score(card.rubric_score, 100)} hint="Weighted across all criteria, out of 100" />}
          {card && <Stat label="Version marked" value={card.submission_version ? `v${card.submission_version}` : "—"} />}
        </StatRow>
        {!own.rank && <p className="text-[13px] text-fg-muted">{lecturer ?? "Your lecturer"} chose not to show ranks to participants.</p>}
        {card && card.criteria.length > 0 ? (
          <ul className="space-y-2.5">
            {card.criteria.map((c) => (
              <li key={c.criterion_id}>
                <details className="group rounded-[var(--r-lg)] border border-line bg-surface open:bg-surface">
                  <summary className="flex cursor-pointer list-none items-center gap-3 px-3.5 py-3 [&::-webkit-details-marker]:hidden">
                    <span className="min-w-0 flex-1">
                      <span className="block text-[14px] font-medium">{c.title}</span>
                      <span className="mt-0.5 flex flex-wrap gap-1.5">
                        {c.status === "escalated" ? (
                          <Badge tone="neutral">Marked by your lecturer</Badge>
                        ) : (
                          c.overridden && <Badge tone="warning">Adjusted by your lecturer</Badge>
                        )}
                        {c.status === "not_scored" && <Badge tone="neutral">Not scored</Badge>}
                      </span>
                    </span>
                    <span className="num text-[15px] font-semibold">{score(c.effective_score, c.max_score)}</span>
                    <span className="text-[12px] text-fg-subtle group-open:hidden">Show</span>
                    <span className="hidden text-[12px] text-fg-subtle group-open:inline">Hide</span>
                  </summary>
                  <div className="space-y-2 border-t border-line px-3.5 py-3">
                    {c.rubric_quote && <QuoteBlock source="The rubric says" tone="rubric">{c.rubric_quote}</QuoteBlock>}
                    {c.proposal_quote ? (
                      <QuoteBlock source="Your proposal says" tone="proposal">{c.proposal_quote}</QuoteBlock>
                    ) : (
                      <p className="text-[13px] text-fg-muted">
                        {c.status === "escalated"
                          ? "No passage in your proposal could be matched to this line, so your lecturer marked it by hand."
                          : "There is no quotation for this criterion."}
                      </p>
                    )}
                  </div>
                </details>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-[13.5px] text-fg-muted">A detailed scorecard is not available for your team.</p>
        )}
      </CardBody>
    </Card>
  );
}

function BackedTeams({ data, root }: { data: ResultsOut; root: string }) {
  const backed = data.backed_teams;
  const hits = backed.filter((b) => b.award !== null).length;
  const invested = backed.reduce((s, b) => s + b.my_investment, 0);
  return (
    <Card>
      <CardHeader
        title="Teams you backed"
        description="How the teams you chose finished. Scores are never shown to investors."
        icon={<IconTile tone="funding"><Coins /></IconTile>}
      />
      {backed.length === 0 ? (
        <EmptyState compact title="You did not back any team">You can only see how teams finished when you have invested in them.</EmptyState>
      ) : (
        <>
          <CardBody className="border-b border-line">
            <StatRow>
              <Stat label="Teams backed" value={num(backed.length)} />
              <Stat label="Placed on the podium" value={num(hits)} tone="award" />
              <Stat label="Hit rate" value={backed.length ? `${Math.round((hits / backed.length) * 100)}%` : "0%"} hint="Backed teams that won an award" />
              <Stat label="Total invested" value={money(invested)} />
            </StatRow>
          </CardBody>
          <TableWrap>
            <Table>
              <thead>
                <tr>
                  <Th>Team</Th>
                  <Th numeric>You put in</Th>
                  <Th>Result</Th>
                </tr>
              </thead>
              <tbody>
                {backed.map((b, i) => (
                  <Tr key={b.team_id ?? i}>
                    <Td className="font-medium">
                      {b.team_id ? (
                        <Link href={`${root}/teams/${b.team_id}`} className="hover:underline">
                          {b.display_name}
                        </Link>
                      ) : (
                        b.display_name
                      )}
                    </Td>
                    <Td numeric>{money(b.my_investment)}</Td>
                    <Td>{b.award ? <AwardBadge award={b.award} /> : <span className="text-[13px] text-fg-muted">No award</span>}</Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </TableWrap>
        </>
      )}
    </Card>
  );
}

export function ResultsView({ cid, role }: { cid: string; role: Role }) {
  const campaign = useCampaign(cid);
  const query = useResults(cid);
  const root = base(role, cid);
  const crumbs = [{ label: campaign.data?.title ?? "Campaign" }, { label: "Results" }];

  if (query.isLoading) {
    return (
      <div aria-busy="true">
        <Crumbs items={crumbs} />
        <Skeleton className="mb-6 h-8 w-48" />
        <Skeleton className="mb-5 h-64" />
        <Skeleton className="h-48" />
      </div>
    );
  }
  if (isApiError(query.error, "RESULTS_NOT_PUBLISHED")) {
    const lecturerName = campaign.data?.lecturer_name ?? "The lecturer";
    const archived = campaign.data?.status === "archived";
    return (
      <div className="space-y-5">
        <Crumbs items={crumbs} />
        <PageHeader eyebrow={campaign.data ? <StatusBadge status={campaign.data.status} /> : undefined} title="Results" description={campaign.data?.title} />
        <Card>
          {archived ? (
            <EmptyState icon={Archive} title="Results were not published">
              This campaign was archived without published results. It is now a read-only record.
            </EmptyState>
          ) : (
            <EmptyState icon={Hourglass} title="Results are not published yet">
              The AI Judge only proposes scores. {lecturerName} reads the evidence for each score and confirms the awards personally. Nothing is
              final until then. This page updates by itself when the results go live.
            </EmptyState>
          )}
        </Card>
      </div>
    );
  }
  if (query.isError || !query.data) {
    return (
      <>
        <Crumbs items={crumbs} />
        <PageHeader title="Results" />
        <Notice
          tone="danger"
          title="We could not load the results"
          action={
            <Button size="sm" variant="secondary" onClick={() => query.refetch()}>
              Try again
            </Button>
          }
        >
          {errorMessage(query.error)}
        </Notice>
      </>
    );
  }

  const data = query.data;
  const published = data.status === "published" || data.status === "archived" || !!data.published_at;
  const lecturer = campaign.data?.lecturer_name;

  return (
    <div className="space-y-5">
      <Crumbs items={crumbs} />
      <PageHeader
        title="Results"
        description={published ? `${data.campaign_title}. Confirmed by ${lecturer ?? "your lecturer"}.` : data.campaign_title}
        actions={
          published ? (
            <Button variant="secondary" icon={<Printer />} onClick={() => window.print()} className="no-print">
              Print
            </Button>
          ) : undefined
        }
        className="mb-1"
      />

      {!published ? (
        <Card>
          <EmptyState icon={Hourglass} title="Results are not published yet">
            The AI Judge only proposes scores. {lecturer ?? "The lecturer"} reads the evidence for each score and confirms the awards personally.
            Nothing is final until then. This page updates by itself when the results go live.
          </EmptyState>
        </Card>
      ) : (
        <>
          <PodiumCard data={data} />

          {role === "student" && data.own_team && (
            <OwnScorecard own={data.own_team} total={data.ranking?.length ?? 0} lecturer={lecturer} />
          )}
          {role === "investor" && <BackedTeams data={data} root={root} />}

          {data.ranking && data.ranking.length > 0 && (
            <Card>
              <CardHeader
                title="Ranking"
                description="Order only. Other teams' scores are private."
                icon={<IconTile><AwardIcon /></IconTile>}
              />
              <TableWrap>
                <Table>
                  <thead>
                    <tr>
                      <Th numeric className="w-16">Rank</Th>
                      <Th>Team</Th>
                      <Th>Award</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.ranking.map((r) => (
                      <Tr key={r.team_id} selected={r.is_own_team}>
                        <Td numeric className="font-medium">{r.rank}</Td>
                        <Td className="font-medium">
                          {r.display_name}
                          {r.is_own_team && <span className="ml-2 align-middle"><Badge tone="primary">Your team</Badge></span>}
                        </Td>
                        <Td>{r.award ? <AwardBadge award={r.award} /> : <span className="text-fg-subtle">—</span>}</Td>
                      </Tr>
                    ))}
                  </tbody>
                </Table>
              </TableWrap>
            </Card>
          )}

          {role === "investor" && data.funding && data.funding.length > 0 && (
            <Card>
              <CardHeader title="Funding by team" description={data.funding_note ?? undefined} />
              <TableWrap>
                <Table>
                  <thead>
                    <tr>
                      <Th>Team</Th>
                      <Th numeric>Raised</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.funding.map((f) => (
                      <Tr key={f.team_id}>
                        <Td className="font-medium">{f.display_name}</Td>
                        <Td numeric>{f.total === null ? "Hidden" : money(f.total)}</Td>
                      </Tr>
                    ))}
                  </tbody>
                </Table>
              </TableWrap>
            </Card>
          )}

          {data.funding_note && role === "student" && <p className="text-[12.5px] text-fg-subtle">{data.funding_note}</p>}

          {role === "student" && (
            <Notice tone="neutral" icon={MessageSquareWarning} title="Disagree with a score?" className="no-print">
              Talk to {lecturer ?? "your lecturer"}. They can read the evidence for any criterion and change a score. Every change is written to
              the audit log. {data.published_at && `Results were published on ${date(data.published_at)}.`}
            </Notice>
          )}
          <p className="hidden text-[12px] text-fg-subtle print:block">
            {pluralize(data.podium.length, "award")} announced. Virtual dollars only; no real money was used.
          </p>
        </>
      )}
    </div>
  );
}
