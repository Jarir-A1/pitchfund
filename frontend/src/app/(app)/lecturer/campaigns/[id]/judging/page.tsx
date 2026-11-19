"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { FlaskConical, Lock, Megaphone, ShieldAlert, Undo2 } from "lucide-react";
import { Crumbs } from "@/components/shell/crumbs";
import { PublishDialog } from "@/components/judging/publish-dialog";
import { Podium } from "@/components/judging/podium";
import { ResultsTable } from "@/components/judging/results-table";
import { RunPanel } from "@/components/judging/run-panel";
import { ScoreComposition } from "@/components/judging/score-composition";
import { TrustCard } from "@/components/judging/trust-card";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { useConfirm } from "@/components/ui/dialog";
import { EmptyState, Notice, Skeleton } from "@/components/ui/feedback";
import { PageHeader, Split } from "@/components/ui/page";
import { useCampaignEvents } from "@/lib/events";
import { api, errorMessage } from "@/lib/api";
import { judgingApi, PRE_JUDGING, useCampaign, useIntegrityCount, useJudging, useJudgingMutation, usePublishedResults } from "@/lib/queries/judging";

export default function Page() {
  const { id } = useParams<{ id: string }>();
  const confirm = useConfirm();
  const [liveMessage, setLiveMessage] = useState<string | null>(null);
  const [publishOpen, setPublishOpen] = useState(false);

  const campaign = useCampaign(id);
  const status = campaign.data?.status;
  const locked = !!status && PRE_JUDGING.includes(status);
  const judging = useJudging(id, !!status && !locked);
  const published = status === "published" || status === "archived";
  const results = usePublishedResults(id, published);
  const integrity = useIntegrityCount(id, status === "review");
  const revise = useJudgingMutation(id, (reason: string) => judgingApi.revise(id, reason), { success: "The results are open for review again." });

  const qc = useQueryClient();
  // locked -> review: the lecturer starts auditing the cited evidence (IR Figure 3).
  const startReview = useMutation({
    mutationFn: () => api.post(`/campaigns/${id}/transition`, { to: "review" }),
    onSuccess: async () => {
      await qc.invalidateQueries();
      toast.success("Review started", { description: "You can now mark escalated criteria, override scores and choose the awards." });
    },
    onError: (err) => toast.error(errorMessage(err)),
  });

  useCampaignEvents(id, (e) => {
    if (e.type === "judge_progress") {
      const m = e.data?.message;
      setLiveMessage(typeof m === "string" ? m : null);
    }
  });

  const base = `/lecturer/campaigns/${id}`;
  const crumbs = [{ label: "Campaigns", href: "/lecturer" }, { label: campaign.data?.title ?? "Campaign", href: base }, { label: "Judging" }];
  const overview = judging.data;
  const flagged = integrity.data?.reciprocity.flagged_count ?? 0;
  const itemsToReview = integrity.data?.items_to_review ?? 0;
  // Trust the backend's own check: after a reopen the scores shown can come from an out-of-date run.
  const reviewMove = campaign.data?.manage?.transitions.find((t) => t.to === "review");
  const canStartReview = status === "locked" && !!reviewMove?.allowed;

  const header = (
    <PageHeader
      eyebrow={status ? <StatusBadge status={status} /> : undefined}
      title="Judging"
      description="The AI Judge scores each proposal against your rubric and quotes its evidence. You review the evidence, adjust the awards, then publish."
      actions={
        <Button asChild variant="secondary" icon={<FlaskConical />}>
          <Link href={`${base}/evaluation`}>Evaluation lab</Link>
        </Button>
      }
    />
  );

  if (campaign.isLoading) {
    return (
      <>
        <Crumbs items={crumbs} />
        {header}
        <Skeleton className="h-40 w-full" />
      </>
    );
  }
  if (campaign.isError) {
    return (
      <>
        <Crumbs items={crumbs} />
        {header}
        <Notice tone="danger" title="This campaign could not be loaded" action={<Button size="sm" variant="secondary" onClick={() => campaign.refetch()}>Try again</Button>}>
          {errorMessage(campaign.error)}
        </Notice>
      </>
    );
  }

  if (locked) {
    return (
      <>
        <Crumbs items={crumbs} />
        {header}
        <Card>
          <EmptyState
            icon={Lock}
            title="Judging opens when submissions are locked"
            action={
              <Button asChild>
                <Link href={`${base}?tab=controls`}>Go to campaign controls</Link>
              </Button>
            }
          >
            This campaign is in the {campaign.data?.status_label?.toLowerCase() ?? status} stage. Teams can still change their proposals and investors can still fund. Lock the campaign when you are ready for the AI Judge to read the final proposals.
          </EmptyState>
        </Card>
      </>
    );
  }

  return (
    <>
      <Crumbs items={crumbs} />
      {header}

      {judging.isLoading || !overview ? (
        judging.isError ? (
          <Notice tone="danger" title="Judging could not be loaded" action={<Button size="sm" variant="secondary" onClick={() => judging.refetch()}>Try again</Button>}>
            {errorMessage(judging.error)}
          </Notice>
        ) : (
          <div className="space-y-5">
            <Skeleton className="h-44 w-full" />
            <Skeleton className="h-72 w-full" />
          </div>
        )
      ) : (
        <div className="space-y-5">
          {!published && <RunPanel campaignId={id} overview={overview} liveMessage={liveMessage} hasResults={overview.proposals.length > 0} />}

          {canStartReview && (
            <Notice
              tone="primary"
              title="The AI Judge has finished. Start your review."
              action={
                <Button size="sm" loading={startReview.isPending} onClick={() => startReview.mutate()}>
                  Start review
                </Button>
              }
            >
              In review you check every quotation, mark the criteria the AI could not evidence, override scores with a reason and choose the awards. Submissions stay frozen.
            </Notice>
          )}

          {published && results.data && <Podium podium={results.data.podium} />}

          {overview.proposals.length === 0 ? (
            !published && (
              <Card>
                <EmptyState icon={FlaskConical} compact title="No results yet">
                  Run the AI Judge to see scores and proposed awards here.
                </EmptyState>
              </Card>
            )
          ) : (
            <Split
              main={
                <>
                  <ResultsTable campaignId={id} rows={overview.proposals} editable={status === "review"} scoringMode={overview.scoring_mode} />
                  <ScoreComposition overview={overview} />
                </>
              }
              aside={
                <>
                  {overview.trust && <TrustCard trust={overview.trust} />}

                  {status === "review" && (
                    <>
                      {flagged > 0 && (
                        <Notice
                          tone="warning"
                          icon={ShieldAlert}
                          title="Possible reciprocal funding"
                          action={
                            <Button asChild size="sm" variant="secondary">
                              <Link href={`${base}?tab=integrity`}>View</Link>
                            </Button>
                          }
                        >
                          {flagged} {flagged === 1 ? "pair of teams" : "pairs of teams"} invested in each other. Funding counts toward the composite, so read the integrity tab first.
                        </Notice>
                      )}
                      <Card>
                        <CardHeader title="Publish the results" description="Students and investors see the final awards." />
                        <CardBody className="space-y-3">
                          {overview.publish_problems.length > 0 && (
                            <Notice tone="warning" title="Not ready to publish">
                              <ul className="list-disc space-y-0.5 pl-4">
                                {overview.publish_problems.map((p) => (
                                  <li key={p}>{p}</li>
                                ))}
                              </ul>
                            </Notice>
                          )}
                          <Button block icon={<Megaphone />} disabled={!overview.can_publish} onClick={() => setPublishOpen(true)}>
                            Confirm and publish
                          </Button>
                        </CardBody>
                      </Card>
                      <PublishDialog campaignId={id} rows={overview.proposals} open={publishOpen} onOpenChange={setPublishOpen} integrityFlags={itemsToReview} />
                    </>
                  )}

                  {status === "published" && (
                    <Card>
                      <CardHeader title="Need to change something?" description="Revising reopens the results for review. Participants will not see them until you publish again." />
                      <CardBody>
                        <Button
                          variant="secondary"
                          block
                          icon={<Undo2 />}
                          loading={revise.isPending}
                          onClick={async () => {
                            const r = await confirm({
                              title: "Revise the published results?",
                              message: "The results go back to review and are hidden from participants until you publish again. This is recorded in the audit log.",
                              confirmLabel: "Revise results",
                              requireReason: { label: "Reason for the revision", placeholder: "For example: a score was marked by hand after an appeal." },
                            });
                            if (r.confirmed && r.reason) revise.mutate(r.reason);
                          }}
                        >
                          Revise results
                        </Button>
                      </CardBody>
                    </Card>
                  )}
                </>
              }
            />
          )}
        </div>
      )}
    </>
  );
}
