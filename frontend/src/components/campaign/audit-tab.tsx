"use client";

import { useMutation } from "@tanstack/react-query";
import { Download, History, ShieldCheck, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { EmptyState, Notice } from "@/components/ui/feedback";
import { Select } from "@/components/ui/field";
import { api, errorMessage } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { dateTime, relative } from "@/lib/format";
import { useAuditLog, type CampaignDetail } from "@/lib/queries/campaign";
import { PanelSkeleton, QueryError } from "./common";

type Verify = components["schemas"]["AuditVerifyOut"];

const FILTERS: { value: string; label: string }[] = [
  { value: "", label: "All actions" },
  { value: "campaign.", label: "Campaign and settings" },
  { value: "team.", label: "Teams" },
  { value: "investor.", label: "Investors" },
  { value: "ledger.", label: "Investments" },
  { value: "rubric.", label: "Rubric" },
  { value: "brief.", label: "Brief" },
  { value: "submission.", label: "Submissions" },
  { value: "judge.", label: "AI Judge runs" },
  { value: "score.", label: "Score overrides" },
  { value: "award.", label: "Awards" },
  { value: "notice.", label: "Data notice" },
];

export function AuditTab({ campaign }: { campaign: CampaignDetail }) {
  const [action, setAction] = useState("");
  const q = useAuditLog(campaign.id, action);

  const verify = useMutation({ mutationFn: () => api.get<Verify>(`/campaigns/${campaign.id}/audit/verify`) });

  const entries = q.data?.pages.flatMap((p) => p.entries) ?? [];
  const csv = `/api/campaigns/${campaign.id}/audit/export.csv${action ? `?action=${encodeURIComponent(action)}` : ""}`;

  return (
    <div className="space-y-4">
      {verify.data && (
        <Notice
          tone={verify.data.intact ? "success" : "danger"}
          icon={verify.data.intact ? ShieldCheck : TriangleAlert}
          title={verify.data.intact ? "The audit chain is intact" : "The audit chain is broken"}
        >
          {verify.data.message} Checked {verify.data.checked} entries, {verify.data.campaign_entries} of them in this campaign, {relative(verify.data.checked_at)}.
        </Notice>
      )}
      {verify.isError && <Notice tone="danger" title="We could not check the chain">{errorMessage(verify.error)}</Notice>}

      <Card>
        <CardHeader
          title="Audit trail"
          description="Every change to this campaign, newest first. Each entry is linked to the one before it, so edits made outside PitchFund show up."
          icon={<History className="size-4 text-fg-subtle" aria-hidden />}
          actions={
            <>
              <Button size="sm" variant="secondary" icon={<ShieldCheck />} onClick={() => verify.mutate()} loading={verify.isPending}>
                Verify chain
              </Button>
              <Button asChild size="sm" variant="secondary" icon={<Download />}>
                <a href={csv} download>Export CSV</a>
              </Button>
            </>
          }
        />
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3 sm:px-5">
          <label htmlFor="audit-filter" className="text-[13px] font-medium">Show</label>
          <Select id="audit-filter" value={action} onChange={(e) => setAction(e.target.value)} className="max-w-[260px]">
            {FILTERS.map((f) => (
              <option key={f.value} value={f.value}>{f.label}</option>
            ))}
          </Select>
          <span className="num text-[12.5px] text-fg-subtle">{entries.length} shown</span>
        </div>

        {q.isPending ? (
          <div className="p-4"><PanelSkeleton rows={5} /></div>
        ) : q.isError ? (
          <div className="p-4"><QueryError error={q.error} onRetry={() => q.refetch()} /></div>
        ) : entries.length === 0 ? (
          <EmptyState compact icon={History} title="Nothing recorded for this filter">Choose All actions to see everything.</EmptyState>
        ) : (
          <>
            <TableWrap>
              <Table>
                <thead>
                  <tr>
                    <Th>When</Th>
                    <Th>Who</Th>
                    <Th>What happened</Th>
                    <Th>Entry</Th>
                  </tr>
                </thead>
                <tbody>
                  {entries.map((e) => {
                    const reason = typeof e.payload?.reason === "string" ? e.payload.reason : null;
                    return (
                      <Tr key={e.id}>
                        <Td className="whitespace-nowrap align-top text-fg-muted">{dateTime(e.created_at)}</Td>
                        <Td className="whitespace-nowrap align-top">
                          <div>{e.actor_name ?? "System"}</div>
                          {e.actor_role && <div className="text-[12px] capitalize text-fg-subtle">{e.actor_role}</div>}
                        </Td>
                        <Td className="min-w-[260px] align-top">
                          <div>{e.summary}</div>
                          {reason && <div className="mt-1 text-[12.5px] text-fg-muted">Reason: <span className="quote">{reason}</span></div>}
                        </Td>
                        <Td className="whitespace-nowrap align-top">
                          <Badge tone="outline" title={`Hash ${e.hash}`}>#{e.id}</Badge>
                          <div className="mt-1 font-mono text-[11px] text-fg-subtle" title={e.hash}>{e.hash.slice(0, 10)}</div>
                        </Td>
                      </Tr>
                    );
                  })}
                </tbody>
              </Table>
            </TableWrap>
            {q.hasNextPage && (
              <div className="flex justify-center border-t border-line p-3">
                <Button variant="secondary" size="sm" onClick={() => q.fetchNextPage()} loading={q.isFetchingNextPage}>
                  Load more
                </Button>
              </div>
            )}
          </>
        )}
      </Card>
    </div>
  );
}
