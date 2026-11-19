"use client";

import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Notice } from "@/components/ui/feedback";
import type { components } from "@/lib/api-types";
import { copyText } from "./common";

export type Invite = components["schemas"]["InviteOut"];

/** Shown after people are invited. In demo and console-email mode the API returns the sign-up link. */
export function InviteLinksDialog({ invites, onClose, title = "Invitations created" }: { invites: Invite[]; onClose: () => void; title?: string }) {
  const pending = invites.filter((i) => i.needs_activation);
  const withLinks = pending.filter((i) => i.dev_link);
  return (
    <Dialog
      open={invites.length > 0}
      onOpenChange={(o) => !o && onClose()}
      title={title}
      description={pending.length ? "These people need to set a password before they can sign in." : "Everyone already has an account."}
      footer={<Button onClick={onClose}>Done</Button>}
    >
      <div className="space-y-4">
        {withLinks.length > 0 ? (
          <Notice tone="info" title="Email is in demo mode">
            No emails are sent. Copy each link and open it to finish the account.
          </Notice>
        ) : pending.length > 0 ? (
          <Notice tone="success">Invitation emails are on their way.</Notice>
        ) : null}
        <ul className="divide-y divide-line rounded-[var(--r)] border border-line">
          {invites.map((i) => (
            <li key={i.user_id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2.5">
              <div className="min-w-0">
                <div className="truncate text-[13.5px] font-medium">{i.full_name || i.email}</div>
                <div className="truncate text-[12.5px] text-fg-muted">
                  {i.email} · {i.created ? "New account" : "Existing account"}
                  {!i.needs_activation && ", already active"}
                </div>
              </div>
              {i.dev_link && (
                <Button size="sm" variant="secondary" onClick={() => copyText(i.dev_link!, "Invite link copied")}>
                  Copy invite link
                </Button>
              )}
            </li>
          ))}
        </ul>
      </div>
    </Dialog>
  );
}
