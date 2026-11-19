"use client";

import { Megaphone } from "lucide-react";
import { useState } from "react";
import { AwardBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Checkbox } from "@/components/ui/field";
import { Notice } from "@/components/ui/feedback";
import { judgingApi, useJudgingMutation, type ProposalRow } from "@/lib/queries/judging";
import { sortProposals } from "./results-table";

export function PublishDialog({
  campaignId,
  rows,
  open,
  onOpenChange,
  integrityFlags,
}: {
  campaignId: string;
  rows: ProposalRow[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  integrityFlags: number;
}) {
  const [ack, setAck] = useState(false);
  const publish = useJudgingMutation(campaignId, () => judgingApi.publish(campaignId), {
    success: "Results published. Students and investors can now see them.",
  });
  const awarded = sortProposals(rows).filter((r) => r.final_award);

  function close(next: boolean) {
    if (!next) setAck(false);
    onOpenChange(next);
  }

  return (
    <Dialog
      open={open}
      onOpenChange={close}
      title="Confirm and publish the awards"
      description="Publishing shows these awards to every student and investor in the campaign."
      footer={
        <>
          <Button variant="ghost" onClick={() => close(false)}>
            Cancel
          </Button>
          <Button
            icon={<Megaphone />}
            disabled={!ack || awarded.length === 0}
            loading={publish.isPending}
            onClick={() => publish.mutate(undefined, { onSuccess: () => close(false) })}
          >
            Publish results
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {awarded.length === 0 ? (
          <Notice tone="warning">No team has a final award yet. Choose the awards in the results table first.</Notice>
        ) : (
          <ul className="divide-y divide-line rounded-[var(--r-lg)] border border-line">
            {awarded.map((r) => (
              <li key={r.team_id} className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-[13.5px]">
                <span className="font-medium">{r.team_name}</span>
                <AwardBadge award={r.final_award} />
              </li>
            ))}
          </ul>
        )}
        {integrityFlags > 0 && (
          <Notice tone="warning">
            The integrity report has {integrityFlags} {integrityFlags === 1 ? "item" : "items"} to review. Check them before you publish.
          </Notice>
        )}
        <Checkbox
          checked={ack}
          onCheckedChange={setAck}
          label="I have read the integrity report"
          description="This is recorded in the audit log. You can still revise the results later, with a reason."
        />
      </div>
    </Dialog>
  );
}
