"use client";

import { Crumbs } from "@/components/shell/crumbs";
import { StatusBadge } from "@/components/ui/badge";
import { PageHeader } from "@/components/ui/page";
import { useCampaign, type Role } from "@/lib/queries/participant";
import { PitchGrid } from "./pitch-grid";

export function BrowsePage({ cid, role }: { cid: string; role: Role }) {
  const campaign = useCampaign(cid);
  const c = campaign.data;
  return (
    <div>
      <Crumbs items={[{ label: c?.title ?? "Campaign" }, { label: "Browse teams" }]} />
      <PageHeader
        eyebrow={c ? <StatusBadge status={c.status} /> : undefined}
        title="Browse teams"
        description={
          role === "student"
            ? "Read the pitches and back the teams you believe in. You cannot back your own team."
            : "Read the pitches and put your virtual dollars into the teams you believe in."
        }
      />
      <PitchGrid cid={cid} role={role} />
    </div>
  );
}
