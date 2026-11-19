"use client";

import { Archive, ArrowRight, BarChart3, Copy, Lock, Scale, Undo2 } from "lucide-react";
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Notice } from "@/components/ui/feedback";
import type { CampaignDetail, TransitionOption } from "@/lib/queries/campaign";
import { judgingHref } from "./paths";
import { useTransitionAction } from "./transitions";

const KIND_BADGE: Record<TransitionOption["kind"], { label: string; tone: "primary" | "warning" | "danger" }> = {
  advance: { label: "Next stage", tone: "primary" },
  reopen: { label: "Go back", tone: "warning" },
  archive: { label: "Final", tone: "danger" },
};

export function ControlsTab({ campaign }: { campaign: CampaignDetail }) {
  const t = useTransitionAction(campaign.id);
  const options = campaign.manage?.transitions ?? [];
  const judgingLocked = ["draft", "open", "funding"].includes(campaign.status);

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader title="Lifecycle" description={campaign.status_description} />
        {options.length === 0 ? (
          <CardBody>
            <p className="text-[13.5px] text-fg-muted">
              {campaign.status === "archived" ? "This campaign is archived. There is nothing more to change." : "No stage changes are available right now."}
            </p>
          </CardBody>
        ) : (
          <ul className="divide-y divide-line">
            {options.map((o) => {
              const kind = KIND_BADGE[o.kind];
              return (
                <li key={o.to} className="flex flex-col gap-3 px-4 py-4 sm:flex-row sm:items-start sm:justify-between sm:px-5">
                  <div className="min-w-0 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[14px] font-medium">{o.label}</span>
                      <Badge tone={kind.tone}>{kind.label}</Badge>
                      {o.requires_reason && <Badge tone="outline">Needs a reason</Badge>}
                    </div>
                    {(o.problems ?? []).length > 0 && (
                      <ul className="list-disc space-y-0.5 pl-5 text-[13px] text-danger">
                        {o.problems!.map((p) => (
                          <li key={p}>{p}</li>
                        ))}
                      </ul>
                    )}
                    {(o.warnings ?? []).length > 0 && (
                      <ul className="list-disc space-y-0.5 pl-5 text-[13px] text-fg-muted">
                        {o.warnings!.map((p) => (
                          <li key={p}>{p}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                  <Button
                    variant={o.kind === "archive" ? "danger" : o.kind === "reopen" ? "secondary" : "primary"}
                    icon={o.kind === "archive" ? <Archive /> : o.kind === "reopen" ? <Undo2 /> : <ArrowRight />}
                    disabled={!o.allowed || t.pending}
                    loading={t.pending}
                    onClick={() => t.run(o)}
                    className="shrink-0"
                  >
                    {o.label}
                  </Button>
                </li>
              );
            })}
          </ul>
        )}
      </Card>

      <Card>
        <CardHeader title="Judging and awards" description="The AI Judge proposes scores with quoted evidence. You confirm every award." icon={<Scale className="size-4 text-fg-subtle" aria-hidden />} />
        <CardBody className="space-y-4">
          {judgingLocked && (
            <Notice tone="info" icon={Lock} title="Judging unlocks when you lock the campaign">
              Close and lock submissions first. Nothing is scored while teams can still change their work.
            </Notice>
          )}
          <div className="flex flex-wrap gap-2">
            <Button asChild variant={judgingLocked ? "secondary" : "primary"} icon={judgingLocked ? <Lock /> : <Scale />}>
              <Link href={judgingHref(campaign.id)}>Open judging</Link>
            </Button>
            <Button asChild variant="secondary" icon={<BarChart3 />}>
              <Link href={`/lecturer/campaigns/${campaign.id}/evaluation`}>Evaluation lab</Link>
            </Button>
          </div>
        </CardBody>
      </Card>

      <Card>
        <CardHeader title="Start a new cohort" description="Copy this campaign's rules, rubric and brief into a new draft." icon={<Copy className="size-4 text-fg-subtle" aria-hidden />} />
        <CardBody className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <p className="max-w-[60ch] text-[13.5px] text-fg-muted">
            Teams, investors, funding and results are not copied. This campaign stays exactly as it is.
          </p>
          <Button variant="secondary" icon={<Copy />} onClick={t.startNewCohort}>
            Start a new cohort
          </Button>
        </CardBody>
      </Card>
    </div>
  );
}
