"use client";

import { Check } from "lucide-react";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { date } from "@/lib/format";
import type { CampaignDetail } from "@/lib/queries/participant";
import { cn } from "@/lib/utils";

const STEPS: { key: string; title: string; text: string; at: keyof CampaignDetail["timeline"] }[] = [
  { key: "open", title: "Open", text: "Upload your proposal, slides and video. Use the Pitch Coach as often as you need.", at: "opened_at" },
  { key: "funding", title: "Funding", text: "Classmates and investors back teams with virtual dollars. You back other teams too.", at: "funding_started_at" },
  { key: "locked", title: "Locked", text: "Everything is frozen. The AI Judge reads each proposal and quotes its evidence.", at: "locked_at" },
  { key: "review", title: "In review", text: "Your lecturer checks every quote the AI Judge used and decides the awards.", at: "review_started_at" },
  { key: "published", title: "Published", text: "Awards are announced. You see your scorecard and your ranking.", at: "published_at" },
];

const ORDER = ["draft", "open", "funding", "locked", "review", "published", "archived"];

export function LifecycleTimeline({ campaign }: { campaign: CampaignDetail }) {
  const current = ORDER.indexOf(campaign.status);
  // A campaign can be archived early, so an archived campaign only ticks the steps it really reached.
  const archived = campaign.status === "archived";
  return (
    <Card>
      <CardHeader title="What happens next" description={campaign.status_description} />
      <CardBody>
        <ol className="space-y-0">
          {STEPS.map((s, i) => {
            const idx = ORDER.indexOf(s.key);
            const when = campaign.timeline[s.at] as string | null;
            const state = archived && !when ? "skipped" : idx < current ? "done" : idx === current ? "current" : "todo";
            return (
              <li key={s.key} className="relative flex gap-3 pb-5 last:pb-0" aria-current={state === "current" ? "step" : undefined}>
                {i < STEPS.length - 1 && <span className="absolute left-[10px] top-6 h-[calc(100%-18px)] w-px bg-line" aria-hidden />}
                <span
                  className={cn(
                    "relative mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border text-[10px]",
                    state === "done" && "border-success bg-success text-on-fill",
                    state === "current" && "border-primary bg-primary text-on-fill",
                    (state === "todo" || state === "skipped") && "border-line-strong bg-surface text-fg-subtle",
                  )}
                  aria-hidden
                >
                  {state === "done" ? <Check className="size-3" strokeWidth={3} /> : <span className="num">{i + 1}</span>}
                </span>
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className={cn("text-[13.5px] font-semibold", (state === "todo" || state === "skipped") && "text-fg-muted")}>{s.title}</h3>
                    {state === "current" && <span className="text-[12px] font-medium text-link">You are here</span>}
                    {state === "skipped" && <span className="text-[12px] text-fg-subtle">Not reached</span>}
                    {when && state !== "todo" && <span className="text-[12px] text-fg-subtle">{date(when)}</span>}
                  </div>
                  <p className="text-[13px] text-fg-muted">{s.text}</p>
                </div>
              </li>
            );
          })}
        </ol>
      </CardBody>
    </Card>
  );
}
