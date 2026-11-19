"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { KeyRound, MoreHorizontal, Pencil, Plus, Trash2, UserPlus, Users } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button, IconButton } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { Dialog, useConfirm } from "@/components/ui/dialog";
import { EmptyState, Notice } from "@/components/ui/feedback";
import { Field, Input } from "@/components/ui/field";
import { TeamMark } from "@/components/ui/identity";
import { Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger } from "@/components/ui/menu";
import { api, ApiError, errorMessage } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { money } from "@/lib/format";
import { campaignKeys, useTeams, type CampaignDetail, type TeamRow } from "@/lib/queries/campaign";
import { CopyChip, PanelSkeleton, QueryError } from "./common";
import { EmailChipInput, isEmail } from "./email-chips";
import { InviteLinksDialog, type Invite } from "./invite-links";

type TeamFormResult = components["schemas"]["TeamFormResult"];
type MemberResult = components["schemas"]["MemberResult"];
type RemoveResult = components["schemas"]["TeamRemoveResult"];

function useTeamRefresh(campaignId: string) {
  const qc = useQueryClient();
  return () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: campaignKeys.teams(campaignId) }),
      qc.invalidateQueries({ queryKey: campaignKeys.overview(campaignId) }),
      qc.invalidateQueries({ queryKey: campaignKeys.integrity(campaignId) }),
    ]);
}

export function TeamsTab({ campaign }: { campaign: CampaignDetail }) {
  const q = useTeams(campaign.id);
  const [forming, setForming] = useState(false);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [renaming, setRenaming] = useState<TeamRow | null>(null);
  const [managing, setManaging] = useState<string | null>(null);
  const refresh = useTeamRefresh(campaign.id);
  const confirm = useConfirm();

  const regenerate = useMutation({
    mutationFn: (teamId: string) => api.post<{ join_code: string }>(`/teams/${teamId}/join-code/regenerate`),
    onSuccess: async () => {
      await refresh();
      toast.success("A new join code is ready. The old one no longer works.");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const remove = useMutation({
    mutationFn: (teamId: string) => api.delete<RemoveResult>(`/teams/${teamId}`),
    onSuccess: async (r) => {
      await refresh();
      toast.success(
        r.refunded_investments
          ? `${r.name} removed. ${r.refunded_investments} ${r.refunded_investments === 1 ? "investment" : "investments"} (${money(r.refunded_amount)}) went back to the backers.`
          : `${r.name} removed.`,
        { description: "A removed team cannot be restored. Form it again if this was a mistake." },
      );
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  async function askRemove(t: TeamRow) {
    const { confirmed } = await confirm({
      title: `Remove ${t.name}?`,
      message: (
        <div className="space-y-2">
          <p>
            The team leaves the campaign and its {t.members.length} {t.members.length === 1 ? "member" : "members"} lose access to the room.
            {t.funding.investments > 0
              ? ` ${t.funding.investments} ${t.funding.investments === 1 ? "investment" : "investments"} worth ${money(t.funding.total)} will be refunded to the backers' wallets.`
              : " It has no investments, so nothing is refunded."}
          </p>
          <p>This is saved in the audit trail and cannot be undone.</p>
        </div>
      ),
      confirmLabel: "Remove team",
      tone: "danger",
    });
    if (confirmed) remove.mutate(t.id);
  }

  async function askRegenerate(t: TeamRow) {
    const { confirmed } = await confirm({
      title: "Replace the join code?",
      message: `Students who have not joined ${t.name} yet will need the new code. The old code stops working.`,
      confirmLabel: "Replace code",
    });
    if (confirmed) regenerate.mutate(t.id);
  }

  if (q.isPending) return <PanelSkeleton />;
  if (q.isError) return <QueryError error={q.error} onRetry={() => q.refetch()} />;
  const { teams, can_edit } = q.data;
  const managingTeam = teams.find((t) => t.id === managing) ?? null;

  return (
    <div className="space-y-4">
      {!can_edit && (
        <Notice tone="info" title="Teams are fixed now">
          Teams can only be changed while the campaign is a draft, open or in funding.
        </Notice>
      )}
      <Card>
        <CardHeader
          title="Teams"
          description={`${teams.length} ${teams.length === 1 ? "team" : "teams"}. Each member gets a wallet and a private project room.`}
          icon={<Users className="size-4 text-fg-subtle" aria-hidden />}
          actions={
            <Button size="sm" icon={<Plus />} onClick={() => setForming(true)} disabled={!can_edit}>
              Form team
            </Button>
          }
        />
        {teams.length === 0 ? (
          <EmptyState
            compact
            icon={Users}
            title="No teams yet"
            action={
              can_edit ? (
                <Button size="sm" icon={<Plus />} onClick={() => setForming(true)}>
                  Form your first team
                </Button>
              ) : undefined
            }
          >
            Teams are made from student emails. Students who have no account get an invitation.
          </EmptyState>
        ) : (
          <TableWrap>
            <Table>
              <thead>
                <tr>
                  <Th>Team</Th>
                  <Th>Members</Th>
                  <Th>Join code</Th>
                  <Th>Submission</Th>
                  <Th numeric>Backed</Th>
                  <Th>
                    <span className="sr-only">Actions</span>
                  </Th>
                </tr>
              </thead>
              <tbody>
                {teams.map((t) => (
                  <Tr key={t.id}>
                    <Td>
                      <div className="flex items-center gap-2.5">
                        <TeamMark name={t.name} code={t.code} colorIndex={t.color_index} size="sm" />
                        <div className="min-w-0">
                          <div className="font-medium">
                            {t.name} <span className="font-normal text-fg-subtle">{t.code}</span>
                          </div>
                          {t.idea && <div className="max-w-[220px] truncate text-[12.5px] text-fg-muted">{t.idea}</div>}
                        </div>
                      </div>
                    </Td>
                    <Td>
                      <ul className="space-y-1">
                        {t.members.map((m) => (
                          <li key={m.user_id} className="flex items-center gap-2 whitespace-nowrap text-[13px]">
                            <span title={m.email}>{m.full_name}</span>
                            {m.role_in_team === "lead" && <Badge tone="primary">Lead</Badge>}
                            {m.activated ? <Badge tone="success">Active</Badge> : <Badge tone="warning" title="They have not set a password yet.">Invited</Badge>}
                          </li>
                        ))}
                      </ul>
                    </Td>
                    <Td>
                      <CopyChip value={t.join_code} label="join code" />
                    </Td>
                    <Td>
                      <SubmissionChips s={t.submission} />
                    </Td>
                    <Td numeric>
                      <div className="font-medium text-funding">{money(t.funding.total)}</div>
                      <div className="text-[12px] font-normal text-fg-subtle">{t.funding.backers} backers</div>
                    </Td>
                    <Td className="w-10 text-right">
                      <Menu>
                        <MenuTrigger asChild>
                          <IconButton label={`Actions for ${t.name}`} size="sm">
                            <MoreHorizontal />
                          </IconButton>
                        </MenuTrigger>
                        <MenuContent>
                          <MenuItem icon={<UserPlus />} disabled={!can_edit} onSelect={() => setManaging(t.id)}>
                            Manage members
                          </MenuItem>
                          <MenuItem icon={<Pencil />} disabled={!can_edit} onSelect={() => setRenaming(t)}>
                            Rename team
                          </MenuItem>
                          <MenuItem icon={<KeyRound />} disabled={!can_edit} onSelect={() => askRegenerate(t)}>
                            Replace join code
                          </MenuItem>
                          <MenuSeparator />
                          <MenuItem icon={<Trash2 />} danger disabled={!can_edit} onSelect={() => askRemove(t)}>
                            Remove team
                          </MenuItem>
                        </MenuContent>
                      </Menu>
                    </Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </TableWrap>
        )}
      </Card>

      <FormTeamDialog
        campaignId={campaign.id}
        open={forming}
        onClose={() => setForming(false)}
        onDone={(res) => {
          setForming(false);
          refresh();
          toast.success(`${res.team.name} formed with ${res.team.members.length} ${res.team.members.length === 1 ? "member" : "members"}.`);
          if (res.invites.some((i) => i.needs_activation)) setInvites(res.invites);
        }}
      />
      <RenameDialog team={renaming} onClose={() => setRenaming(null)} onDone={() => { setRenaming(null); refresh(); }} />
      <MembersDialog
        team={managingTeam}
        onClose={() => setManaging(null)}
        onChanged={(invite) => {
          refresh();
          if (invite?.needs_activation) setInvites([invite]);
        }}
      />
      <InviteLinksDialog invites={invites} onClose={() => setInvites([])} />
    </div>
  );
}

function SubmissionChips({ s }: { s: TeamRow["submission"] }) {
  if (!s) return <Badge>Nothing uploaded</Badge>;
  const proposalTone = s.proposal_status === "ready" ? "success" : s.proposal_status === "failed" ? "danger" : s.proposal ? "warning" : "neutral";
  const proposalText = !s.proposal ? "No proposal" : s.proposal_status === "ready" ? "Proposal ready" : s.proposal_status === "failed" ? "Proposal failed" : "Proposal processing";
  return (
    <div className="flex flex-wrap gap-1">
      <Badge tone={proposalTone} title={s.proposal_filename ?? undefined}>{proposalText}</Badge>
      <Badge tone={s.slides ? "success" : "neutral"}>{s.slides ? "Slides" : "No slides"}</Badge>
      <Badge tone={s.video ? "success" : "neutral"}>{s.video ? "Video" : "No video"}</Badge>
      <span className="num w-full text-[12px] text-fg-subtle">Version {s.version_no}</span>
    </div>
  );
}

/* ----------------------------------------------------------------------------- dialogs */

function FormTeamDialog({ campaignId, open, onClose, onDone }: { campaignId: string; open: boolean; onClose: () => void; onDone: (r: TeamFormResult) => void }) {
  const [name, setName] = useState("");
  const [idea, setIdea] = useState("");
  const [emails, setEmails] = useState<string[]>([]);
  const [errors, setErrors] = useState<{ name?: string; idea?: string; emails?: string; form?: string }>({});

  const m = useMutation({
    mutationFn: () => api.post<TeamFormResult>(`/campaigns/${campaignId}/teams`, { name: name.trim(), idea: idea.trim(), member_emails: emails }),
    onSuccess: (res) => {
      setName("");
      setIdea("");
      setEmails([]);
      setErrors({});
      onDone(res);
    },
    onError: (err) => {
      if (err instanceof ApiError && err.field === "name") setErrors({ name: err.message });
      else if (err instanceof ApiError && err.field === "idea") setErrors({ idea: err.message });
      else if (err instanceof ApiError && (err.field?.startsWith("member_emails") || err.field === "email")) setErrors({ emails: err.message });
      else setErrors({ form: errorMessage(err) });
    },
  });

  function submit() {
    const e: typeof errors = {};
    if (!name.trim()) e.name = "Give the team a name.";
    if (idea.length > 160) e.idea = "Keep the idea to 160 characters.";
    if (emails.length === 0) e.emails = "Add at least one member email.";
    else if (emails.some((x) => !isEmail(x))) e.emails = "One of the emails is not valid. Remove it or fix it.";
    setErrors(e);
    if (Object.keys(e).length === 0) m.mutate();
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => !o && !m.isPending && onClose()}
      title="Form a team"
      description="Members who have no account yet receive an invitation. Everyone gets a wallet."
      size="md"
      onSubmit={submit}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={m.isPending}>
            Cancel
          </Button>
          <Button type="submit" loading={m.isPending}>
            Form team
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Team name" required error={errors.name} htmlFor="ft-name">
          <Input id="ft-name" value={name} onChange={(e) => setName(e.target.value)} invalid={!!errors.name} autoComplete="off" />
        </Field>
        <Field label="Idea in one line" hint={`${idea.length}/160. Shown on the team's pitch card.`} error={errors.idea} htmlFor="ft-idea">
          <Input id="ft-idea" value={idea} onChange={(e) => setIdea(e.target.value)} invalid={!!errors.idea} maxLength={170} autoComplete="off" />
        </Field>
        <EmailChipInput label="Member emails" value={emails} onChange={(v) => { setEmails(v); setErrors((p) => ({ ...p, emails: undefined })); }} error={errors.emails} markLead />
        {errors.form && <Notice tone="danger">{errors.form}</Notice>}
      </div>
    </Dialog>
  );
}

function RenameDialog({ team, onClose, onDone }: { team: TeamRow | null; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [seen, setSeen] = useState<string | null>(null);
  if (team && seen !== team.id) {
    setSeen(team.id);
    setName(team.name);
    setError(null);
  }
  const m = useMutation({
    mutationFn: () => api.patch(`/teams/${team!.id}`, { name: name.trim() }),
    onSuccess: () => {
      toast.success("Team renamed.");
      onDone();
    },
    onError: (e) => setError(errorMessage(e)),
  });
  return (
    <Dialog
      open={!!team}
      onOpenChange={(o) => !o && onClose()}
      title="Rename team"
      size="sm"
      onSubmit={() => (name.trim() ? m.mutate() : setError("Give the team a name."))}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" loading={m.isPending}>
            Save name
          </Button>
        </>
      }
    >
      <Field label="Team name" error={error} htmlFor="rn-name">
        <Input id="rn-name" value={name} onChange={(e) => setName(e.target.value)} invalid={!!error} autoComplete="off" />
      </Field>
    </Dialog>
  );
}

function MembersDialog({ team, onClose, onChanged }: { team: TeamRow | null; onClose: () => void; onChanged: (invite?: Invite | null) => void }) {
  const confirm = useConfirm();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);

  const add = useMutation({
    mutationFn: () => api.post<MemberResult>(`/teams/${team!.id}/members`, { email: email.trim().toLowerCase() }),
    onSuccess: (r) => {
      setEmail("");
      setError(null);
      toast.success("Member added.");
      onChanged(r.invite);
    },
    onError: (e) => setError(errorMessage(e)),
  });
  const drop = useMutation({
    mutationFn: (userId: string) => api.delete<MemberResult>(`/teams/${team!.id}/members/${userId}`),
    onSuccess: () => {
      toast.success("Member removed.");
      onChanged();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  async function askDrop(userId: string, name: string) {
    const { confirmed } = await confirm({
      title: `Remove ${name}?`,
      message: "They lose access to this team's room. Their wallet stays, and any money they invested stays where it is.",
      confirmLabel: "Remove member",
      tone: "danger",
    });
    if (confirmed) drop.mutate(userId);
  }

  return (
    <Dialog
      open={!!team}
      onOpenChange={(o) => !o && onClose()}
      title={team ? `Members of ${team.name}` : "Members"}
      size="md"
      footer={<Button onClick={onClose}>Done</Button>}
    >
      {team && (
        <div className="space-y-5">
          <ul className="divide-y divide-line rounded-[var(--r)] border border-line">
            {team.members.map((m) => (
              <li key={m.user_id} className="flex items-center justify-between gap-3 px-3 py-2.5">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 text-[13.5px] font-medium">
                    <span className="truncate">{m.full_name}</span>
                    {m.role_in_team === "lead" && <Badge tone="primary">Lead</Badge>}
                    {!m.activated && <Badge tone="warning">Invited</Badge>}
                  </div>
                  <div className="truncate text-[12.5px] text-fg-muted">{m.email}</div>
                </div>
                <Button size="sm" variant="ghost" onClick={() => askDrop(m.user_id, m.full_name)} disabled={team.members.length <= 1 || drop.isPending}>
                  Remove
                </Button>
              </li>
            ))}
          </ul>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!isEmail(email.trim())) return setError("Enter a valid email address.");
              add.mutate();
            }}
            noValidate
            className="space-y-2"
          >
            <Field label="Add a member" error={error} htmlFor="am-email">
              <div className="flex gap-2">
                <Input id="am-email" type="email" value={email} onChange={(e) => { setEmail(e.target.value); setError(null); }} invalid={!!error} placeholder="name@university.edu" autoComplete="off" />
                <Button type="submit" variant="secondary" loading={add.isPending}>
                  Add
                </Button>
              </div>
            </Field>
          </form>
        </div>
      )}
    </Dialog>
  );
}
