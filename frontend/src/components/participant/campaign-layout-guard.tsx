"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck } from "lucide-react";
import { useParams } from "next/navigation";
import type { ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { api, errorMessage } from "@/lib/api";
import { useCampaignEvents } from "@/lib/events";
import { useCampaign, useNotice, type NoticeOut } from "@/lib/queries/participant";

/** Layout wrapper for /student/c/[cid] and /investor/c/[cid]: loads the campaign, starts the live stream and gates on the data notice (FR33). */
export function CampaignLayoutGuard({ children }: { children: ReactNode }) {
  const { cid } = useParams<{ cid: string }>();
  const campaign = useCampaign(cid);
  useCampaignEvents(cid);

  if (campaign.isLoading) {
    return (
      <div className="space-y-4" aria-busy="true">
        <Skeleton className="h-7 w-64" />
        <Skeleton className="h-4 w-96 max-w-full" />
        <div className="grid gap-4 sm:grid-cols-3">
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
          <Skeleton className="h-28" />
        </div>
      </div>
    );
  }
  if (campaign.isError || !campaign.data) {
    return (
      <Notice
        tone="danger"
        title="We could not open this campaign"
        action={
          <Button size="sm" variant="secondary" onClick={() => campaign.refetch()}>
            Try again
          </Button>
        }
      >
        {errorMessage(campaign.error)}
      </Notice>
    );
  }

  // An archived campaign is a read-only record and its notice cannot be acknowledged, so it never blocks.
  const needsNotice = campaign.data.viewer.notice_acknowledged === false && campaign.data.status !== "archived";
  return (
    <>
      {children}
      {needsNotice && <DataNoticeGate cid={cid} />}
    </>
  );
}

function DataNoticeGate({ cid }: { cid: string }) {
  const qc = useQueryClient();
  const notice = useNotice(cid);
  const ack = useMutation({
    mutationFn: () => api.post<NoticeOut>(`/me/notices/${cid}/ack`),
    onSuccess: () => {
      toast.success("Thank you. Your acknowledgement is recorded.");
      qc.invalidateQueries({ queryKey: ["campaign", cid] });
      qc.invalidateQueries({ queryKey: ["notice", cid] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  // The server says there is nothing to acknowledge (already done, or not allowed now): do not lock the viewer out.
  if (notice.data && notice.data.can_acknowledge === false) return null;

  return (
    <Dialog
      open
      onOpenChange={() => {
        /* Required step: closed only by acknowledging. */
      }}
      title="How your data is used"
      description={notice.data ? `${notice.data.campaign_title}, run by ${notice.data.lecturer_name}` : "Please read this before you continue."}
      size="md"
      footer={
        <Button
          icon={<ShieldCheck />}
          loading={ack.isPending}
          disabled={!notice.data}
          onClick={() => ack.mutate()}
        >
          I have read this
        </Button>
      }
    >
      {notice.isLoading && (
        <div className="space-y-2">
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-5/6" />
          <Skeleton className="h-4 w-2/3" />
        </div>
      )}
      {notice.isError && <Notice tone="danger" title="We could not load the notice">{errorMessage(notice.error)}</Notice>}
      {notice.data && (
        <div className="space-y-3 text-[13.5px] leading-relaxed">
          <p className="whitespace-pre-wrap text-fg">{notice.data.text}</p>
          <p className="text-fg-muted">
            Your data is kept for <span className="num font-medium text-fg">{notice.data.retention_days}</span> days after the campaign
            ends. You must acknowledge this notice to use PitchFund.
          </p>
        </div>
      )}
    </Dialog>
  );
}
