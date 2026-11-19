"use client";

import { ArrowRight, CalendarDays, Scale, Trophy } from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, type ReactNode } from "react";
import { AuditTab } from "@/components/campaign/audit-tab";
import { QueryError } from "@/components/campaign/common";
import { ControlsTab } from "@/components/campaign/controls-tab";
import { IntegrityTab } from "@/components/campaign/integrity-tab";
import { InvestorsTab } from "@/components/campaign/investors-tab";
import { LifecycleStepper } from "@/components/campaign/lifecycle-stepper";
import { OverviewTab } from "@/components/campaign/overview-tab";
import { CAMPAIGN_TABS, judgingHref, type CampaignTab } from "@/components/campaign/paths";
import { RubricTab } from "@/components/campaign/rubric-tab";
import { SettingsTab } from "@/components/campaign/settings-tab";
import { TeamsTab } from "@/components/campaign/teams-tab";
import { useTransitionAction } from "@/components/campaign/transitions";
import { Crumbs } from "@/components/shell/crumbs";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { TabPanel, Tabs } from "@/components/ui/menu";
import { PageHeader } from "@/components/ui/page";
import { date } from "@/lib/format";
import { useCampaignEvents } from "@/lib/events";
import { ApiError } from "@/lib/api";
import { useCampaign, type CampaignDetail } from "@/lib/queries/campaign";
import { pluralize } from "@/lib/utils";

const TAB_LABELS: Record<CampaignTab, string> = {
  overview: "Overview",
  teams: "Teams",
  investors: "Investors",
  rubric: "Rubric and brief",
  settings: "Settings",
  integrity: "Integrity",
  audit: "Audit trail",
  controls: "Controls",
};

export default function Page() {
  return (
    <Suspense fallback={<Skeleton className="h-64 w-full" />}>
      <CampaignPage />
    </Suspense>
  );
}

function CampaignPage() {
  const { id } = useParams<{ id: string }>();
  const q = useCampaign(id);
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const { live } = useCampaignEvents(id);

  const requested = search.get("tab") ?? "overview";
  const tab: CampaignTab = (CAMPAIGN_TABS as readonly string[]).includes(requested) ? (requested as CampaignTab) : "overview";
  const setTab = (next: string) => router.replace(next === "overview" ? pathname : `${pathname}?tab=${next}`, { scroll: false });

  if (q.isPending) {
    return (
      <div className="space-y-5">
        <Skeleton className="h-9 w-72" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }
  if (q.isError) {
    const missing = q.error instanceof ApiError && (q.error.status === 404 || q.error.status === 403);
    return (
      <>
        <Crumbs items={[{ label: "Campaigns", href: "/lecturer" }, { label: "Campaign" }]} />
        {missing ? (
          <Notice tone="warning" title="We could not find this campaign" action={<Button asChild size="sm" variant="secondary"><Link href="/lecturer">Back to campaigns</Link></Button>}>
            It may have been removed, or it belongs to another lecturer.
          </Notice>
        ) : (
          <QueryError error={q.error} onRetry={() => q.refetch()} title="We could not load this campaign" />
        )}
      </>
    );
  }

  const c = q.data;
  return (
    <>
      <Crumbs items={[{ label: "Campaigns", href: "/lecturer" }, { label: c.title }]} />
      <Header campaign={c} live={live} />
      <Card className="mb-6">
        <CardBody className="space-y-4">
          <LifecycleStepper status={c.status} timeline={c.timeline} />
          <BlockedNotice campaign={c} />
        </CardBody>
      </Card>

      <Tabs value={tab} onValueChange={setTab} items={CAMPAIGN_TABS.map((t) => ({ value: t, label: TAB_LABELS[t] }))}>
        <TabPanel value="overview"><OverviewTab campaign={c} /></TabPanel>
        <TabPanel value="teams"><TeamsTab campaign={c} /></TabPanel>
        <TabPanel value="investors"><InvestorsTab campaign={c} /></TabPanel>
        <TabPanel value="rubric"><RubricTab campaign={c} /></TabPanel>
        <TabPanel value="settings"><SettingsTab campaign={c} /></TabPanel>
        <TabPanel value="integrity"><IntegrityTab campaign={c} /></TabPanel>
        <TabPanel value="audit"><AuditTab campaign={c} /></TabPanel>
        <TabPanel value="controls"><ControlsTab campaign={c} /></TabPanel>
      </Tabs>
    </>
  );
}

function Header({ campaign: c, live }: { campaign: CampaignDetail; live: boolean }) {
  const t = useTransitionAction(c.id);
  const advance = c.manage?.transitions.find((o) => o.kind === "advance");
  const running = ["open", "funding"].includes(c.status);

  let action: ReactNode = null;
  if (["draft", "open", "funding"].includes(c.status) && advance) {
    action = (
      <Button icon={<ArrowRight />} onClick={() => t.run(advance)} disabled={!advance.allowed} loading={t.pending} title={advance.allowed ? undefined : (advance.problems ?? []).join(" ")}>
        {advance.label}
      </Button>
    );
  } else if (c.status === "locked") {
    action = (
      <Button asChild icon={<Scale />}>
        <Link href={judgingHref(c.id)}>Run the AI Judge</Link>
      </Button>
    );
  } else if (c.status === "review") {
    action = (
      <Button asChild icon={<Scale />}>
        <Link href={judgingHref(c.id)}>Review awards</Link>
      </Button>
    );
  } else if (c.status === "published") {
    action = (
      <Button asChild variant="secondary" icon={<Trophy />}>
        <Link href={judgingHref(c.id)}>View results</Link>
      </Button>
    );
  }

  return (
    <PageHeader
      eyebrow={
        <>
          <StatusBadge status={c.status} />
          {c.module_code && <Badge>{c.module_code}</Badge>}
          {live && <Badge tone="success" live title="This page updates as things happen.">Live</Badge>}
        </>
      }
      title={c.title}
      description={
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="inline-flex items-center gap-1.5">
            <CalendarDays className="size-3.5" aria-hidden />
            {date(c.opens_at)} to {date(c.closes_at)}
          </span>
          {running && c.days_left !== null && (
            <span className="num font-medium text-fg">
              {pluralize(Math.max(0, c.days_left), "day")} left
            </span>
          )}
          <span>{c.status_description}</span>
        </span>
      }
      actions={action}
    />
  );
}

/** Says why the next stage is not available yet, in plain words. */
function BlockedNotice({ campaign: c }: { campaign: CampaignDetail }) {
  const advance = c.manage?.transitions.find((o) => o.kind === "advance");
  if (!advance || advance.allowed || !["draft", "open", "funding"].includes(c.status)) return null;
  return (
    <Notice tone="warning" title={`Before you can ${advance.label.toLowerCase()}`}>
      <ul className="list-disc space-y-0.5 pl-5">
        {(advance.problems ?? []).map((p) => (
          <li key={p}>{p}</li>
        ))}
      </ul>
    </Notice>
  );
}
