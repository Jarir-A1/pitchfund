"use client";

import { ArrowRight, Users } from "lucide-react";
import Link from "next/link";
import { Crumbs } from "@/components/shell/crumbs";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody } from "@/components/ui/card";
import { Stat, StatRow } from "@/components/ui/data";
import { EmptyState, Notice, Skeleton } from "@/components/ui/feedback";
import { TeamMark } from "@/components/ui/identity";
import { PageHeader, Split } from "@/components/ui/page";
import { errorMessage } from "@/lib/api";
import { money, num } from "@/lib/format";
import { useCampaign, usePitch, useRoom, useSubmission, type CampaignDetail, type SubmissionView, type TeamRoom } from "@/lib/queries/participant";
import { pluralize } from "@/lib/utils";
import { CoachPanel } from "./coach-panel";
import { FundingCard } from "./funding-card";
import { PitchEditor } from "./pitch-editor";
import { RubricCard } from "./rubric-card";
import { SubmissionCard } from "./submission-card";
import { TeamCard } from "./team-card";
import { LifecycleTimeline } from "./timeline";

/** One sentence that says what the team should do now. */
function nextStep(campaign: CampaignDetail, room: TeamRoom, sub: SubmissionView | undefined): { title: string; text: string; tone: "info" | "primary" | "success" | "warning" | "neutral" } {
  const proposal = sub?.current?.proposal ?? null;
  const status = campaign.status;
  if (status === "draft") return { tone: "neutral", title: "Your lecturer is still setting up", text: "You will be able to upload your work when the campaign opens." };
  if (status === "open" || status === "funding") {
    if (!proposal) return { tone: "primary", title: "Upload your proposal", text: "The Pitch Coach and the AI Judge both read it. You can replace it as often as you like." };
    if (proposal.status === "processing") return { tone: "info", title: "We are checking your proposal", text: "This takes a moment. The page updates by itself." };
    if (proposal.status === "failed") return { tone: "warning", title: "Your proposal could not be read", text: proposal.error ?? "Upload it again, or export it as a PDF." };
    if (!room.pitch.summary.trim()) return { tone: "primary", title: "Write your pitch card", text: "Investors read your idea and summary before anything else." };
    if (!sub?.current?.video) return { tone: "primary", title: "Add a video link", text: "A short video helps backers understand your idea quickly." };
    if (status === "open") return { tone: "success", title: "You are ready for funding", text: "Run the Pitch Coach on your draft, then wait for the funding window. You can still improve your work." };
    return { tone: "success", title: "Funding is open", text: "Back other teams with your virtual dollars, and keep polishing your pitch." };
  }
  if (status === "locked") return { tone: "neutral", title: "Your submission is locked", text: "The AI Judge is reading the proposals. Nothing more to do right now." };
  if (status === "review") return { tone: "neutral", title: "Your lecturer is reviewing", text: "They are checking the evidence behind every score." };
  if (status === "archived" && !campaign.timeline.published_at) {
    return { tone: "neutral", title: "The campaign is archived", text: "This campaign was closed without published results." };
  }
  return { tone: "success", title: "Results are out", text: "Open the results page to see your scorecard." };
}

export function StudentRoomPage({ cid }: { cid: string }) {
  const campaign = useCampaign(cid);
  const tid = campaign.data?.viewer.team_id ?? null;
  const room = useRoom(tid);
  const sub = useSubmission(tid);
  const pitch = usePitch(tid ?? "");

  const crumbs = [{ label: campaign.data?.title ?? "Campaign" }, { label: "Project room" }];

  if (campaign.isLoading || (tid && room.isLoading)) {
    return (
      <div aria-busy="true">
        <Crumbs items={crumbs} />
        <Skeleton className="mb-2 h-8 w-72" />
        <Skeleton className="mb-6 h-4 w-96 max-w-full" />
        <Skeleton className="mb-5 h-24" />
        <div className="grid gap-5 lg:grid-cols-[1fr_340px]">
          <Skeleton className="h-96" />
          <Skeleton className="h-96" />
        </div>
      </div>
    );
  }
  if (campaign.data && !tid) {
    return (
      <>
        <Crumbs items={crumbs} />
        <PageHeader title="Project room" />
        <Card>
          <EmptyState
            icon={Users}
            title="You are not in a team yet"
            action={
              <Button asChild>
                <Link href="/student?join=1">Join a team</Link>
              </Button>
            }
          >
            Ask a teammate for the join code, or ask your lecturer to add you.
          </EmptyState>
        </Card>
      </>
    );
  }
  if (!campaign.data || room.isError || !room.data) {
    return (
      <>
        <Crumbs items={crumbs} />
        <Notice
          tone="danger"
          title="We could not open your project room"
          action={
            <Button size="sm" variant="secondary" onClick={() => (room.isError ? room.refetch() : campaign.refetch())}>
              Try again
            </Button>
          }
        >
          {errorMessage(room.error ?? campaign.error)}
        </Notice>
      </>
    );
  }

  const c = campaign.data;
  const r = room.data;
  const slots = [sub.data?.current?.proposal, sub.data?.current?.slides, sub.data?.current?.video].filter(Boolean).length;
  const step = nextStep(c, r, sub.data);
  const funding = pitch.data?.totals_visible ? pitch.data.funding : null;

  const main = (
    <>
      <SubmissionCard tid={r.team_id} canUpload={r.permissions.can_upload} />
      {/* Keyed on the pitch text, not updated_at: that is the team row's timestamp, which also moves when low visibility or the name changes. */}
      <PitchEditor key={JSON.stringify([r.pitch.idea, r.pitch.summary, r.pitch.highlights])} room={r} />
      <CoachPanel tid={r.team_id} canUse={r.permissions.can_use_coach} />
    </>
  );
  const aside = (
    <>
      <FundingCard tid={r.team_id} />
      <LifecycleTimeline campaign={c} />
      <RubricCard cid={cid} />
      <TeamCard room={r} />
    </>
  );

  return (
    <div>
      <Crumbs items={crumbs} />
      <PageHeader
        eyebrow={
          <>
            <StatusBadge status={c.status} />
            <Badge tone="outline">{r.code}</Badge>
          </>
        }
        title={
          <span className="flex items-center gap-3">
            <TeamMark name={r.name} code={r.code} colorIndex={r.color_index} size="lg" />
            <span className="min-w-0">{r.name}</span>
          </span>
        }
        description={r.pitch.idea || "Write your idea in one line on the pitch card below."}
        actions={
          <Button asChild variant="secondary" icon={<ArrowRight />}>
            <Link href={`/student/c/${cid}/browse`}>Browse teams</Link>
          </Button>
        }
      />

      <Card className="mb-5">
        <CardBody>
          <StatRow>
            <Stat label="Raised" value={funding ? money(funding.total) : "Hidden"} tone={funding ? "funding" : "default"} flashKey={funding?.total} />
            <Stat label="Backers" value={funding ? num(funding.backers) : "Hidden"} flashKey={funding?.backers} />
            <Stat label="Submitted" value={`${slots} of 3`} hint="Proposal, slides, video" />
            <Stat label="Days left" value={c.days_left === null ? "—" : c.days_left < 0 ? "Closed" : num(c.days_left)} hint={c.closes_at ? undefined : "No closing date"} />
            <Stat size="sm" label="Campaign" value={<span className="text-[15px]">{c.title}</span>} hint={`${c.lecturer_name}, ${pluralize(r.members.length, "member")}`} />
          </StatRow>
        </CardBody>
      </Card>

      <Notice tone={step.tone} title={step.title} className="mb-5">
        {step.text}
      </Notice>

      <Split main={main} aside={aside} />
    </div>
  );
}
