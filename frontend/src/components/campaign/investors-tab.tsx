"use client";

import { useMutation } from "@tanstack/react-query";
import { Handshake, Plus } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Meter, Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { Dialog, useConfirm } from "@/components/ui/dialog";
import { EmptyState, Notice } from "@/components/ui/feedback";
import { Field, Input, Select } from "@/components/ui/field";
import { api, ApiError, errorMessage } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { money } from "@/lib/format";
import { useInvestors, useRefreshCampaign, type CampaignDetail, type InvestorRow } from "@/lib/queries/campaign";
import { PanelSkeleton, QueryError } from "./common";
import { isEmail } from "./email-chips";
import { InviteLinksDialog, type Invite } from "./invite-links";
import { campaignHref } from "./paths";

type InviteBody = components["schemas"]["InvestorInviteRequest"];
type InviteResult = components["schemas"]["InvestorInviteResult"];

const TYPES: { value: InviteBody["investor_type"]; label: string }[] = [
  { value: "alumni", label: "Alumni" },
  { value: "industry", label: "Industry partner" },
  { value: "academic", label: "Academic" },
  { value: "other", label: "Other" },
];

export function InvestorsTab({ campaign }: { campaign: CampaignDetail }) {
  const q = useInvestors(campaign.id);
  const confirm = useConfirm();
  const [inviting, setInviting] = useState(false);
  const [links, setLinks] = useState<Invite[]>([]);
  // Investors feed the readiness checks, so refresh the whole campaign, not only this list.
  const refresh = useRefreshCampaign(campaign.id);
  // Undo re-invites the investor, which the backend only allows while inviting is allowed.
  const canUndo = q.data?.can_invite ?? false;
  // The backend refuses removal once the campaign is archived.
  const canRemove = campaign.status !== "archived";

  const reinstate = useMutation({
    mutationFn: (body: InviteBody) => api.post<InviteResult>(`/campaigns/${campaign.id}/investors`, body),
    onSuccess: async () => {
      await refresh();
      toast.success("Investor restored.");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const remove = useMutation({
    mutationFn: ({ inv }: { inv: InvestorRow; undo: boolean }) => api.delete<InvestorRow>(`/campaigns/${campaign.id}/investors/${inv.user_id}`),
    onSuccess: async (_r, { inv, undo }) => {
      await refresh();
      toast(`${inv.full_name} removed.`, {
        description: "Their investments stay in place.",
        duration: 9000,
        action: undo
          ? {
              label: "Undo",
              onClick: () =>
                reinstate.mutate({
                  full_name: inv.full_name,
                  email: inv.email,
                  investor_type: (inv.investor_type as InviteBody["investor_type"]) ?? "other",
                  organisation: inv.organisation,
                  opening_balance: inv.opening_balance,
                }),
            }
          : undefined,
      });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  async function askRemove(inv: InvestorRow) {
    const { confirmed } = await confirm({
      title: `Remove ${inv.full_name}?`,
      message: `They can no longer sign in to this campaign or invest. The ${money(inv.invested)} they already invested stays with the teams. ${
        canUndo ? "You can undo this straight afterwards." : "This cannot be undone at this stage."
      }`,
      confirmLabel: "Remove investor",
      tone: "danger",
    });
    // Remember what the dialog promised, so the toast offers Undo only when it said so.
    if (confirmed) remove.mutate({ inv, undo: canUndo });
  }

  if (q.isPending) return <PanelSkeleton />;
  if (q.isError) return <QueryError error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;

  return (
    <div className="space-y-4">
      {!d.enabled && (
        <Notice
          tone="info"
          title="External investors are switched off"
          action={
            <Button asChild size="sm" variant="secondary">
              <Link href={campaignHref(campaign.id, "settings")}>Open settings</Link>
            </Button>
          }
        >
          Turn them on in Settings, under Visibility and privacy, to invite alumni and industry guests.
        </Notice>
      )}
      <Card>
        <CardHeader
          title="Investors"
          description={`Each starts with ${money(d.default_opening_balance)} unless you set another amount. A wallet is complete after backing ${d.min_required} different teams.`}
          icon={<Handshake className="size-4 text-fg-subtle" aria-hidden />}
          actions={
            <Button size="sm" icon={<Plus />} onClick={() => setInviting(true)} disabled={!d.can_invite}>
              Invite investor
            </Button>
          }
        />
        {d.investors.length === 0 ? (
          <EmptyState
            compact
            icon={Handshake}
            title="No investors yet"
            action={
              d.can_invite ? (
                <Button size="sm" icon={<Plus />} onClick={() => setInviting(true)}>
                  Invite an investor
                </Button>
              ) : undefined
            }
          >
            Alumni and industry guests add outside perspective. Each one needs a wallet before they can back anyone.
          </EmptyState>
        ) : (
          <TableWrap>
            <Table>
              <thead>
                <tr>
                  <Th>Investor</Th>
                  <Th>Type</Th>
                  <Th>Wallet</Th>
                  <Th numeric>Teams backed</Th>
                  <Th>Status</Th>
                  <Th>
                    <span className="sr-only">Actions</span>
                  </Th>
                </tr>
              </thead>
              <tbody>
                {d.investors.map((i) => (
                  <Tr key={i.user_id} className={i.revoked ? "opacity-60" : undefined}>
                    <Td>
                      <div className="font-medium">{i.full_name}</div>
                      <div className="text-[12.5px] text-fg-muted">{i.email}</div>
                    </Td>
                    <Td>
                      <div className="capitalize">{i.investor_type ?? "Other"}</div>
                      {i.organisation && <div className="text-[12.5px] text-fg-muted">{i.organisation}</div>}
                    </Td>
                    <Td className="min-w-[200px]">
                      <Meter value={i.invested} max={Math.max(i.opening_balance, 1)} tone="funding" size="sm" label={`${i.full_name} wallet used`} />
                      <div className="num mt-1 flex justify-between text-[12px] text-fg-muted">
                        <span>{money(i.invested)} invested</span>
                        <span>{money(i.balance)} left</span>
                      </div>
                    </Td>
                    <Td numeric>{i.distinct_teams}</Td>
                    <Td>
                      <div className="flex flex-wrap gap-1">
                        {i.revoked ? <Badge tone="danger">Removed</Badge> : i.activated ? <Badge tone="success">Active</Badge> : <Badge tone="warning" title="They have not set a password yet.">Invited</Badge>}
                        {!i.revoked && (i.complete ? <Badge tone="funding">Complete</Badge> : <Badge>Not complete</Badge>)}
                      </div>
                    </Td>
                    <Td className="text-right">
                      {!i.revoked && canRemove && (
                        <Button size="sm" variant="ghost" onClick={() => askRemove(i)} disabled={remove.isPending}>
                          Remove
                        </Button>
                      )}
                    </Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </TableWrap>
        )}
      </Card>

      <InviteDialog
        campaignId={campaign.id}
        defaultBalance={d.default_opening_balance}
        open={inviting}
        onClose={() => setInviting(false)}
        onDone={(r) => {
          setInviting(false);
          refresh();
          toast.success(r.reinstated ? `${r.investor.full_name} is back on the campaign.` : `${r.investor.full_name} invited.`);
          if (r.invite.needs_activation) setLinks([r.invite]);
        }}
      />
      <InviteLinksDialog invites={links} onClose={() => setLinks([])} title="Invitation created" />
    </div>
  );
}

function InviteDialog({ campaignId, defaultBalance, open, onClose, onDone }: { campaignId: string; defaultBalance: number; open: boolean; onClose: () => void; onDone: (r: InviteResult) => void }) {
  const [form, setForm] = useState({ full_name: "", email: "", investor_type: "alumni" as InviteBody["investor_type"], organisation: "", balance: "" });
  const [errors, setErrors] = useState<Record<string, string>>({});

  const m = useMutation({
    mutationFn: () =>
      api.post<InviteResult>(`/campaigns/${campaignId}/investors`, {
        full_name: form.full_name.trim(),
        email: form.email.trim().toLowerCase(),
        investor_type: form.investor_type,
        organisation: form.organisation.trim() || null,
        opening_balance: form.balance ? Number(form.balance) : null,
      }),
    onSuccess: (r) => {
      setForm({ full_name: "", email: "", investor_type: "alumni", organisation: "", balance: "" });
      setErrors({});
      onDone(r);
    },
    onError: (err) => {
      if (err instanceof ApiError && err.field) setErrors({ [err.field === "opening_balance" ? "balance" : err.field]: err.message });
      else setErrors({ form: errorMessage(err) });
    },
  });

  const set = (k: string, v: string) => {
    setForm((p) => ({ ...p, [k]: v }));
    setErrors((p) => ({ ...p, [k]: "", form: "" }));
  };

  function submit() {
    const e: Record<string, string> = {};
    if (!form.full_name.trim()) e.full_name = "Enter the investor's name.";
    if (!isEmail(form.email.trim())) e.email = "Enter a valid email address.";
    setErrors(e);
    if (Object.keys(e).length === 0) m.mutate();
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => !o && !m.isPending && onClose()}
      title="Invite an investor"
      description="They get their own wallet and can back any team except by the rules you set."
      onSubmit={submit}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={m.isPending}>
            Cancel
          </Button>
          <Button type="submit" loading={m.isPending}>
            Send invitation
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Full name" required error={errors.full_name} htmlFor="iv-name">
          <Input id="iv-name" value={form.full_name} onChange={(e) => set("full_name", e.target.value)} invalid={!!errors.full_name} autoComplete="off" />
        </Field>
        <Field label="Email" required error={errors.email} htmlFor="iv-email">
          <Input id="iv-email" type="email" value={form.email} onChange={(e) => set("email", e.target.value)} invalid={!!errors.email} autoComplete="off" />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Type" htmlFor="iv-type" error={errors.investor_type}>
            <Select id="iv-type" value={form.investor_type} onChange={(e) => set("investor_type", e.target.value)}>
              {TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Organisation" hint="Optional." htmlFor="iv-org" error={errors.organisation}>
            <Input id="iv-org" value={form.organisation} onChange={(e) => set("organisation", e.target.value)} autoComplete="off" />
          </Field>
        </div>
        <Field label="Starting balance" hint={`Leave empty for the campaign default of ${money(defaultBalance)}.`} error={errors.balance} htmlFor="iv-bal">
          <Input id="iv-bal" inputMode="numeric" value={form.balance} onChange={(e) => set("balance", e.target.value.replace(/\D/g, ""))} invalid={!!errors.balance} className="num max-w-[200px]" placeholder={String(defaultBalance)} />
        </Field>
        {errors.form && <Notice tone="danger">{errors.form}</Notice>}
      </div>
    </Dialog>
  );
}
