"use client";

import { ArrowRight, CircleCheck, Circle, ListChecks, Wallet } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { Meter, Stat, StatRow } from "@/components/ui/data";
import { EmptyState } from "@/components/ui/feedback";
import { TeamMark } from "@/components/ui/identity";
import { Split } from "@/components/ui/page";
import { money, num } from "@/lib/format";
import { useOverview, type CampaignDetail } from "@/lib/queries/campaign";
import { cn } from "@/lib/utils";
import { PanelSkeleton, QueryError } from "./common";
import { stepHref } from "./paths";

export function OverviewTab({ campaign }: { campaign: CampaignDetail }) {
  const q = useOverview(campaign.id);
  if (q.isPending) return <PanelSkeleton rows={5} />;
  if (q.isError) return <QueryError error={q.error} onRetry={() => q.refetch()} />;
  const o = q.data;
  const maxFunding = Math.max(1, ...o.funding_by_team.map((t) => t.total));
  const wc = o.wallet_completion;

  return (
    <div className="space-y-5">
      {o.next_step && (
        <Card className="border-l-[3px] border-l-primary">
          <CardBody className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-3.5">
              <IconTile tone="primary">
                <ListChecks />
              </IconTile>
              <div>
                <div className="text-[12px] font-medium uppercase tracking-[0.04em] text-link">Next step</div>
                <div className="mt-0.5 text-[15px] font-semibold">{o.next_step.title}</div>
                <p className="mt-0.5 text-[13px] text-fg-muted">{o.next_step.text}</p>
              </div>
            </div>
            {o.next_step.action && (
              <Button asChild className="shrink-0">
                <Link href={stepHref(campaign.id, o.next_step.action.target)}>
                  {o.next_step.action.label}
                  <ArrowRight />
                </Link>
              </Button>
            )}
          </CardBody>
        </Card>
      )}

      <Card>
        <CardBody>
          <StatRow>
            <Stat label="Teams" value={num(o.stats.teams)} hint={`${num(o.stats.students)} students`} />
            <Stat label="Investors" value={num(o.stats.investors)} />
            <Stat label="Backed" value={money(o.stats.raised)} tone="funding" hint={`${num(o.stats.investments)} investments`} flashKey={o.stats.raised} />
            <Stat label="Proposals ready" value={`${o.stats.proposals_ready}/${o.stats.teams}`} hint={`${o.stats.submissions} with a submission`} />
            <Stat label="Unspent" value={money(o.stats.unspent)} hint={`Students. Investors ${money(o.stats.investor_unspent)}`} />
          </StatRow>
        </CardBody>
      </Card>

      <Split
        main={
          <Card>
            <CardHeader title="Funding by team" description="Listed by team name, not by rank. The ranking appears only when you publish results." />
            {o.funding_by_team.length === 0 ? (
              <EmptyState compact title="No teams yet">Form your first team on the Teams tab.</EmptyState>
            ) : (
              <ul className="divide-y divide-line">
                {o.funding_by_team.map((t) => (
                  <li key={t.team_id} className="flex items-center gap-3 px-4 py-3 sm:px-5">
                    <TeamMark name={t.name} code={t.code} colorIndex={t.color_index} size="sm" />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-baseline justify-between gap-3">
                        <span className="truncate text-[13.5px] font-medium">
                          {t.name} <span className="font-normal text-fg-subtle">{t.code}</span>
                        </span>
                        <span className="num shrink-0 text-[13.5px] font-semibold text-funding">{money(t.total)}</span>
                      </div>
                      <Meter value={t.total} max={maxFunding} tone="funding" size="sm" label={`${t.name} funding`} className="mt-1.5" />
                      <div className="mt-1 text-[12px] text-fg-subtle">
                        {t.backers} {t.backers === 1 ? "backer" : "backers"}, {t.investments} {t.investments === 1 ? "investment" : "investments"}
                        {t.low_visibility ? ", low visibility" : ""}
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        }
        aside={
          <>
            <Card>
              <CardHeader
                title="Setup checklist"
                description={`${o.checklist_done} of ${o.checklist_total} done`}
                actions={<span className="num text-[13px] text-fg-muted">{Math.round((o.checklist_done / Math.max(1, o.checklist_total)) * 100)}%</span>}
              />
              <CardBody className="pb-1">
                <Meter value={o.checklist_done} max={o.checklist_total} tone="primary" size="sm" label="Setup progress" />
              </CardBody>
              <ul className="divide-y divide-line">
                {o.checklist.map((item) => (
                  <li key={item.key} className="flex items-start gap-3 px-4 py-3 sm:px-5">
                    {item.done ? <CircleCheck className="mt-0.5 size-4 shrink-0 text-success" aria-label="Done" /> : <Circle className="mt-0.5 size-4 shrink-0 text-fg-subtle" aria-label="Not done" />}
                    <div className="min-w-0 flex-1">
                      <div className={cn("text-[13.5px] font-medium", item.done && "text-fg-muted")}>{item.title}</div>
                      <div className="text-[12.5px] text-fg-subtle">{item.hint}</div>
                    </div>
                    {!item.done && item.action && (
                      <Button asChild size="sm" variant="secondary">
                        <Link href={stepHref(campaign.id, item.action.target)}>{item.action.label}</Link>
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            </Card>

            <Card>
              <CardHeader title="Wallet completion" icon={<Wallet className="size-4 text-fg-subtle" aria-hidden />} description={`A wallet is complete after backing ${wc.min_required} different teams.`} />
              <CardBody className="space-y-4">
                <div>
                  <div className="mb-1.5 flex justify-between text-[13px]">
                    <span>All wallets</span>
                    <span className="num text-fg-muted">
                      {wc.complete} of {wc.total} ({Math.round(wc.percent)}%)
                    </span>
                  </div>
                  <Meter value={wc.complete} max={Math.max(wc.total, 1)} tone="funding" label="Wallets complete" />
                </div>
                <div className="grid grid-cols-2 gap-4 text-[13px]">
                  <div>
                    <div className="text-fg-subtle">Students</div>
                    <div className="num font-medium">
                      {wc.students.complete} of {wc.students.total}
                    </div>
                  </div>
                  <div>
                    <div className="text-fg-subtle">Investors</div>
                    <div className="num font-medium">
                      {wc.investors.complete} of {wc.investors.total}
                    </div>
                  </div>
                </div>
              </CardBody>
            </Card>
          </>
        }
      />
    </div>
  );
}
