"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Users } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { Dialog } from "@/components/ui/dialog";
import { Field, Switch, Textarea } from "@/components/ui/field";
import { Avatar } from "@/components/ui/identity";
import { api, ApiError, errorMessage } from "@/lib/api";
import type { TeamRoom } from "@/lib/queries/participant";

function LowVisibility({ room }: { room: TeamRoom }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);

  const change = useMutation({
    mutationFn: (v: { enabled: boolean; reason?: string }) => api.post(`/teams/${room.team_id}/low-visibility`, v),
    onSuccess: (_d, v) => {
      toast.success(v.enabled ? "Low visibility is on." : "Low visibility is off.");
      setOpen(false);
      setReason("");
      setError(null);
      qc.invalidateQueries({ queryKey: ["room", room.team_id] });
      qc.invalidateQueries({ queryKey: ["pitches", room.campaign.id] });
    },
    onError: (e) => {
      if (e instanceof ApiError && e.field === "reason") setError(e.message);
      else {
        setError(errorMessage(e));
        toast.error(errorMessage(e));
      }
    },
  });

  return (
    <>
      <Switch
        checked={room.low_visibility}
        disabled={!room.permissions.can_set_low_visibility || change.isPending}
        label="Low visibility"
        description={
          room.campaign.external_investors_enabled
            ? "When it is on, external investors do not see your pitch. Classmates and your lecturer still do."
            : "When it is on, external investors do not see your pitch. This campaign has none, so it only matters if your lecturer invites them."
        }
        onCheckedChange={(on) => {
          if (on) {
            setError(null);
            setOpen(true);
          } else change.mutate({ enabled: false });
        }}
      />
      <Dialog
        open={open}
        onOpenChange={(o) => !change.isPending && setOpen(o)}
        title="Switch on low visibility"
        description="Tell your lecturer why. The reason is saved in the audit log."
        size="sm"
        onSubmit={() => {
          if (reason.trim().length < 3) {
            setError("Give a short reason.");
            return;
          }
          change.mutate({ enabled: true, reason: reason.trim() });
        }}
        footer={
          <>
            <Button variant="secondary" onClick={() => setOpen(false)} disabled={change.isPending}>
              Cancel
            </Button>
            <Button type="submit" loading={change.isPending}>
              Switch on
            </Button>
          </>
        }
      >
        <Field label="Reason" htmlFor="lv-reason" error={error} required>
          <Textarea id="lv-reason" rows={3} maxLength={500} value={reason} invalid={!!error} onChange={(e) => setReason(e.target.value)} placeholder="For example: our idea is not ready to be shared outside the class." />
        </Field>
      </Dialog>
    </>
  );
}

export function TeamCard({ room }: { room: TeamRoom }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(room.join_code);
      setCopied(true);
      toast.success("Join code copied.");
      setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error("Could not copy. Select the code and copy it yourself.");
    }
  }

  return (
    <Card>
      <CardHeader title="Your team" description={`${room.members.length} ${room.members.length === 1 ? "member" : "members"}`} icon={<IconTile><Users /></IconTile>} />
      <CardBody className="space-y-4">
        <ul className="divide-y divide-line">
          {room.members.map((m) => (
            <li key={m.user_id} className="flex items-center gap-3 py-2 first:pt-0 last:pb-0">
              <Avatar name={m.full_name} size="sm" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5 text-[13.5px] font-medium">
                  <span className="truncate">{m.full_name}</span>
                  {m.is_me && <Badge tone="primary">You</Badge>}
                  {m.role_in_team === "lead" && <Badge>Lead</Badge>}
                  {!m.activated && <Badge tone="warning">Not signed in yet</Badge>}
                </div>
                <div className="truncate text-[12.5px] text-fg-muted">{m.email}</div>
              </div>
            </li>
          ))}
        </ul>

        <div className="rounded-[var(--r)] border border-line bg-surface-2 p-3">
          <div className="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Join code</div>
          <div className="mt-1 flex items-center justify-between gap-3">
            <code className="num font-mono text-[16px] font-semibold tracking-wider">{room.join_code}</code>
            <Button size="sm" variant="secondary" icon={copied ? <Check /> : <Copy />} onClick={copy}>
              {copied ? "Copied" : "Copy"}
            </Button>
          </div>
          <p className="mt-1.5 text-[12.5px] text-fg-muted">A teammate enters this code on the join page to get into the room.</p>
        </div>

        <LowVisibility room={room} />
      </CardBody>
    </Card>
  );
}
