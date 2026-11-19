"use client";

import { ArrowRight, CalendarDays, Coins, ListChecks, Plus } from "lucide-react";
import Link from "next/link";
import { useMemo } from "react";
import { campaignHref, stepHref } from "@/components/campaign/paths";
import { QueryError } from "@/components/campaign/common";
import { Crumbs } from "@/components/shell/crumbs";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardFooter, IconTile } from "@/components/ui/card";
import { Meter, Stat, StatRow } from "@/components/ui/data";
import { EmptyState, Skeleton } from "@/components/ui/feedback";
import { PageHeader, SectionHeader } from "@/components/ui/page";
import { useMe } from "@/lib/auth";
import { date, money, num, pct } from "@/lib/format";
import { useCampaigns, useOverview, type CampaignListItem } from "@/lib/queries/campaign";
import { pluralize } from "@/lib/utils";

const PRIORITY = ["funding", "open", "locked", "review", "draft", "published", "archived"];

function greetingName(fullName: string | undefined): string {
  if (!fullName) return "";
  const parts = fullName.trim().split(/\s+/);
  const isTitle = (p: string) => /^(dr|mr|ms|mrs|prof|assoc|ap)\.?$/i.test(p);
  // Malaysian names: the last part is often the father's name, so greet by title + given name
  // ("Dr. Aisha Rahman" -> "Dr. Aisha"), as the original prototype did.
  if (parts.length > 1 && isTitle(parts[0])) return `${parts[0].replace(/\.?$/, ".")} ${parts[1]}`;
  return parts[0];
}

export default function Page() {
  const me = useMe();
  const campaigns = useCampaigns();
  const list = useMemo(() => campaigns.data?.campaigns ?? [], [campaigns.data]);

  const focus = useMemo(() => {
    const open = list.filter((c) => c.status !== "archived");
    return [...open].sort((a, b) => PRIORITY.indexOf(a.status) - PRIORITY.indexOf(b.status))[0] ?? null;
  }, [list]);

  const totals = useMemo(() => {
    const running = list.filter((c) => ["open", "funding"].includes(c.status)).length;
    return {
      running,
      teams: list.reduce((n, c) => n + (c.stats?.teams ?? 0), 0),
      students: list.reduce((n, c) => n + (c.stats?.students ?? 0), 0),
      raised: list.reduce((n, c) => n + (c.stats?.raised ?? 0), 0),
    };
  }, [list]);

  const name = greetingName(me.data?.user.full_name);

  return (
    <>
      <Crumbs items={[{ label: "Campaigns" }]} />
      <PageHeader
        eyebrow={focus ? <><StatusBadge status={focus.status} />{focus.module_code && <Badge>{focus.module_code}</Badge>}</> : undefined}
        title={name ? `Good to see you, ${name}` : "Your campaigns"}
        description={
          campaigns.isSuccess
            ? list.length === 0
              ? "You have no campaigns yet. Create one to start a semester."
              : `You own ${pluralize(list.length, "campaign")}.` +
                (focus && focus.days_left !== null && ["open", "funding"].includes(focus.status)
                  ? ` ${focus.title} closes in ${pluralize(Math.max(0, focus.days_left), "day")}.`
                  : focus
                    ? ` ${focus.title} is ${focus.status_label.toLowerCase()}.`
                    : "")
            : undefined
        }
        actions={
          <Button asChild icon={<Plus />}>
            <Link href="/lecturer/campaigns/new">Create campaign</Link>
          </Button>
        }
      />

      {campaigns.isPending ? (
        <div className="space-y-5">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-16 w-full" />
          <div className="grid gap-4 md:grid-cols-2">
            <Skeleton className="h-56" />
            <Skeleton className="h-56" />
          </div>
        </div>
      ) : campaigns.isError ? (
        <QueryError error={campaigns.error} onRetry={() => campaigns.refetch()} title="We could not load your campaigns" />
      ) : list.length === 0 ? (
        <Card>
          <EmptyState
            icon={ListChecks}
            title="Start your first campaign"
            action={
              <Button asChild icon={<Plus />}>
                <Link href="/lecturer/campaigns/new">Create campaign</Link>
              </Button>
            }
          >
            A campaign holds one pitch assignment: its rubric, teams, investors, funding rules and awards. Setup takes a few minutes.
          </EmptyState>
        </Card>
      ) : (
        <div className="space-y-6">
          {focus && <NextStepCard campaign={focus} />}

          <Card>
            <CardBody>
              <StatRow>
                <Stat label="Campaigns" value={num(list.length)} hint={`${totals.running} running now`} />
                <Stat label="Teams" value={num(totals.teams)} hint={`${num(totals.students)} students`} />
                <Stat label="Backed so far" value={money(totals.raised)} tone="funding" hint="Across all campaigns" />
                <Stat
                  label="Average per team"
                  value={money(totals.teams ? totals.raised / totals.teams : 0)}
                  hint="Virtual dollars"
                />
              </StatRow>
            </CardBody>
          </Card>

          <section aria-labelledby="my-campaigns">
            <SectionHeader title={<span id="my-campaigns">My campaigns</span>} description="Only campaigns you own appear here." />
            <div className="grid gap-4 md:grid-cols-2">
              {list.map((c) => (
                <CampaignCard key={c.id} c={c} />
              ))}
            </div>
          </section>
        </div>
      )}
    </>
  );
}

function NextStepCard({ campaign }: { campaign: CampaignListItem }) {
  const overview = useOverview(campaign.id);
  if (overview.isPending) return <Skeleton className="h-[84px] w-full" />;
  const step = overview.data?.next_step;
  if (!step) return null;
  return (
    <Card className="border-l-[3px] border-l-primary">
      <CardBody className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-3.5">
          <IconTile tone="primary">
            <ListChecks />
          </IconTile>
          <div className="min-w-0">
            <div className="text-[12px] font-medium uppercase tracking-[0.04em] text-link">Next step · {campaign.title}</div>
            <div className="mt-0.5 text-[15px] font-semibold">{step.title}</div>
            <p className="mt-0.5 text-[13px] text-fg-muted">{step.text}</p>
          </div>
        </div>
        {step.action && (
          <Button asChild className="shrink-0">
            <Link href={stepHref(campaign.id, step.action.target)}>
              {step.action.label}
              <ArrowRight />
            </Link>
          </Button>
        )}
      </CardBody>
    </Card>
  );
}

function CampaignCard({ c }: { c: CampaignListItem }) {
  const teams = c.stats?.teams ?? 0;
  const running = ["open", "funding"].includes(c.status);
  return (
    <Card className="relative flex flex-col transition-shadow hover:shadow-2">
      <CardBody className="flex-1">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="text-[15px] font-semibold leading-snug">
              <Link href={campaignHref(c.id)} className="after:absolute after:inset-0 hover:underline">
                {c.title}
              </Link>
            </h3>
            <div className="mt-1 flex items-center gap-1.5 text-[12.5px] text-fg-muted">
              <CalendarDays className="size-3.5" aria-hidden />
              {date(c.opens_at)} to {date(c.closes_at)}
            </div>
          </div>
          <StatusBadge status={c.status} />
        </div>
        <p className="mt-3 line-clamp-2 text-[13px] leading-relaxed text-fg-muted">{c.description || "No description yet."}</p>

        <div className="mt-4">
          <Meter
            value={c.stats?.proposals_ready ?? 0}
            max={Math.max(teams, 1)}
            tone="funding"
            size="sm"
            label="Proposals ready"
            showValue={
              <>
                <span>Proposals ready</span>
                <span className="num">
                  {c.stats?.proposals_ready ?? 0} of {teams} ({pct(c.stats?.proposals_ready ?? 0, teams)})
                </span>
              </>
            }
          />
        </div>

        <div className="mt-4 flex flex-wrap gap-x-8 gap-y-3">
          <Stat size="sm" label="Teams" value={num(teams)} />
          <Stat size="sm" label="Backed" value={money(c.stats?.raised ?? 0)} tone="funding" />
          <Stat
            size="sm"
            label={running ? "Days left" : c.status === "draft" ? "Closes" : "Closed"}
            value={running ? (c.days_left !== null ? Math.max(0, c.days_left) : "—") : date(c.closes_at)}
          />
        </div>
      </CardBody>
      <CardFooter className="relative justify-between">
        <span className="inline-flex items-center gap-1.5 text-[12.5px] text-fg-subtle">
          <Coins className="size-3.5" aria-hidden />
          {num(c.stats?.students ?? 0)} students, {num(c.stats?.investors ?? 0)} investors
        </span>
        <span className="inline-flex items-center gap-1 text-[13px] font-medium text-link">
          Manage <ArrowRight className="size-3.5" aria-hidden />
        </span>
      </CardFooter>
    </Card>
  );
}
