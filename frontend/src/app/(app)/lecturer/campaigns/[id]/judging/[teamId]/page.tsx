"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { Crumbs } from "@/components/shell/crumbs";
import { CriterionCard } from "@/components/judging/criterion-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { Stat, StatRow } from "@/components/ui/data";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { TeamMark } from "@/components/ui/identity";
import { PageHeader } from "@/components/ui/page";
import { errorMessage } from "@/lib/api";
import { useCampaignEvents } from "@/lib/events";
import { num } from "@/lib/format";
import { useCampaign, useScorecard } from "@/lib/queries/judging";

export default function Page() {
  const { id, teamId } = useParams<{ id: string; teamId: string }>();
  useCampaignEvents(id);
  const campaign = useCampaign(id);
  const card = useScorecard(id, teamId);
  const base = `/lecturer/campaigns/${id}`;
  const data = card.data;
  const crumbs = [
    { label: "Campaigns", href: "/lecturer" },
    { label: campaign.data?.title ?? "Campaign", href: base },
    { label: "Judging", href: `${base}/judging` },
    { label: data?.team_name ?? "Team" },
  ];
  const canEdit = campaign.data?.status === "review";
  const escalated = data?.criteria.filter((c) => c.status === "escalated" && !c.overridden).length ?? 0;
  const verified = data?.criteria.filter((c) => c.status === "verified").length ?? 0;

  return (
    <>
      <Crumbs items={crumbs} />
      <PageHeader
        eyebrow={data && <Badge tone="outline">{data.team_code}</Badge>}
        title={
          <span className="flex items-center gap-3">
            {data && <TeamMark name={data.team_name} code={data.team_code} size="md" />}
            {data ? data.team_name : "Team scorecard"}
          </span>
        }
        description="Check each score against the evidence. The rubric quote and the proposal quote sit side by side, with the passage shown in context."
        actions={
          <Button asChild variant="secondary" icon={<ArrowLeft />}>
            <Link href={`${base}/judging`}>Back to results</Link>
          </Button>
        }
      />

      {card.isLoading && (
        <div className="space-y-4">
          <Skeleton className="h-20 w-full" />
          <Skeleton className="h-64 w-full" />
          <Skeleton className="h-64 w-full" />
        </div>
      )}
      {card.isError && (
        <Notice tone="danger" title="The scorecard could not be loaded" action={<Button size="sm" variant="secondary" onClick={() => card.refetch()}>Try again</Button>}>
          {errorMessage(card.error)}
        </Notice>
      )}

      {data && (
        <div className="space-y-4">
          {!canEdit && campaign.data && (
            <Notice tone="neutral">Scores can be overridden while the campaign is in review. It is now {campaign.data.status_label?.toLowerCase()}.</Notice>
          )}
          {data.run_is_stale && <Notice tone="warning">Investing was reopened after this run. These scores may be out of date. Run the AI Judge again.</Notice>}
          {!data.run_id && <Notice tone="neutral">This team has not been judged yet.</Notice>}

          <Card>
            <CardBody>
              <StatRow>
                <Stat label="Rubric score" value={data.rubric_score === null ? "—" : num(data.rubric_score, 1)} hint="Out of 100" tone="primary" />
                <Stat label="Verified" value={`${verified} of ${data.criteria.length}`} hint="Criteria with matching quotes" tone="funding" />
                <Stat label="To mark by hand" value={escalated} tone={escalated ? "danger" : "default"} hint={escalated ? "Escalated criteria" : "Nothing left to mark"} />
                <Stat label="Proposal version" value={data.submission_version ? `v${data.submission_version}` : "—"} hint={data.is_complete ? "Scorecard complete" : "Scorecard incomplete"} />
              </StatRow>
            </CardBody>
          </Card>

          {data.criteria.map((c) => (
            <CriterionCard key={c.criterion_id} campaignId={id} teamId={teamId} criterion={c} canEdit={canEdit} />
          ))}
        </div>
      )}
    </>
  );
}
