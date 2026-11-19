"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Download, Lock } from "lucide-react";
import { Crumbs } from "@/components/shell/crumbs";
import { AgreementSection } from "@/components/evaluation/agreement-section";
import { CitationSection } from "@/components/evaluation/citation-section";
import { ConsistencySection } from "@/components/evaluation/consistency-section";
import { FairnessSection } from "@/components/evaluation/fairness-section";
import { LengthSection } from "@/components/evaluation/length-section";
import { OrderSection } from "@/components/evaluation/order-section";
import { RetrievalSection } from "@/components/evaluation/retrieval-section";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Meter } from "@/components/ui/data";
import { EmptyState, Notice, Skeleton } from "@/components/ui/feedback";
import { Tabs, TabPanel } from "@/components/ui/menu";
import { PageHeader } from "@/components/ui/page";
import { errorMessage } from "@/lib/api";
import { useCampaignEvents } from "@/lib/events";
import { PRE_JUDGING, useCampaign, useEvaluation } from "@/lib/queries/judging";

const TABS = [
  { value: "consistency", label: "Consistency" },
  { value: "order", label: "Order bias" },
  { value: "length", label: "Length bias" },
  { value: "citations", label: "Citations" },
  { value: "agreement", label: "Agreement" },
  { value: "fairness", label: "Fairness" },
  { value: "retrieval", label: "Retrieval" },
];

const PURPOSE: Record<string, string> = {
  consistency: "Consistency study",
  order_probe: "Order study",
  length_probe: "Length study",
};

export default function Page() {
  const { id } = useParams<{ id: string }>();
  useCampaignEvents(id);
  const [tab, setTab] = useState("consistency");
  const campaign = useCampaign(id);
  const status = campaign.data?.status;
  const locked = !!status && PRE_JUDGING.includes(status);
  const evaluation = useEvaluation(id, !!status && !locked);
  const summary = evaluation.data;
  // The backend records marks and verdicts only while locked, in review or published. An archived campaign is read-only.
  const readOnly = status === "archived";
  const base = `/lecturer/campaigns/${id}`;
  const crumbs = [{ label: "Campaigns", href: "/lecturer" }, { label: campaign.data?.title ?? "Campaign", href: base }, { label: "Judging", href: `${base}/judging` }, { label: "Evaluation lab" }];

  return (
    <>
      <Crumbs items={crumbs} />
      <PageHeader
        title="Evaluation lab"
        description="Tests whether the AI Judge is consistent, fair and honest about its evidence. Each study says what counts as a failure."
        actions={
          <Button asChild variant="secondary" icon={<Download />} disabled={!summary}>
            <a href={`/api/campaigns/${id}/evaluation/export.zip`} download>
              Export data (ZIP)
            </a>
          </Button>
        }
      />

      {(campaign.isLoading || (!locked && evaluation.isLoading)) && (
        <div className="space-y-4">
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-72 w-full" />
        </div>
      )}

      {campaign.isError && (
        <Notice tone="danger" title="This campaign could not be loaded" action={<Button size="sm" variant="secondary" onClick={() => campaign.refetch()}>Try again</Button>}>
          {errorMessage(campaign.error)}
        </Notice>
      )}

      {locked && (
        <Card>
          <EmptyState
            icon={Lock}
            title="The lab opens when submissions are locked"
            action={
              <Button asChild>
                <Link href={`${base}?tab=controls`}>Go to campaign controls</Link>
              </Button>
            }
          >
            The studies run the AI Judge on the final proposals, so they are available once the campaign is locked.
          </EmptyState>
        </Card>
      )}

      {evaluation.isError && !locked && (
        <Notice tone="danger" title="The evaluation could not be loaded" action={<Button size="sm" variant="secondary" onClick={() => evaluation.refetch()}>Try again</Button>}>
          {errorMessage(evaluation.error)}
        </Notice>
      )}

      {summary && (
        <div className="space-y-5">
          {readOnly && (
            <Notice tone="info" title="This campaign is archived">
              The lab is read-only now. You can still read every result and export the data.
            </Notice>
          )}

          {summary.running.length > 0 && (
            <Card>
              <CardHeader title="Studies in progress" description="Each study is a set of judging runs. This page updates by itself." />
              <CardBody className="space-y-3">
                {summary.running.map((r) => (
                  <div key={r.run_id} className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2 text-[13px]">
                      <span className="font-medium">{PURPOSE[r.purpose] ?? r.purpose}</span>
                      {r.condition_label && <span className="text-fg-muted">{r.condition_label}</span>}
                      <Badge tone={r.status === "waiting_for_model" ? "warning" : "ai"} live={r.status === "running"}>
                        {r.status === "waiting_for_model" ? "Waiting for the AI provider" : r.status === "queued" ? "Queued" : "Running"}
                      </Badge>
                    </div>
                    <Meter value={r.completed_tasks} max={Math.max(r.total_tasks, 1)} tone="ai" size="sm" label={`${PURPOSE[r.purpose] ?? r.purpose} progress`} />
                    {r.status_message && <p className="text-[12.5px] text-fg-subtle">{r.status_message}</p>}
                  </div>
                ))}
              </CardBody>
            </Card>
          )}

          <Tabs value={tab} onValueChange={setTab} items={TABS}>
            <TabPanel value="consistency">
              <ConsistencySection cid={id} summary={summary} />
            </TabPanel>
            <TabPanel value="order">
              <OrderSection cid={id} summary={summary} />
            </TabPanel>
            <TabPanel value="length">
              <LengthSection cid={id} summary={summary} />
            </TabPanel>
            <TabPanel value="citations">
              <CitationSection cid={id} summary={summary} readOnly={readOnly} />
            </TabPanel>
            <TabPanel value="agreement">
              <AgreementSection cid={id} summary={summary} readOnly={readOnly} />
            </TabPanel>
            <TabPanel value="fairness">
              <FairnessSection summary={summary} />
            </TabPanel>
            <TabPanel value="retrieval">
              <RetrievalSection summary={summary} />
            </TabPanel>
          </Tabs>
        </div>
      )}
    </>
  );
}
