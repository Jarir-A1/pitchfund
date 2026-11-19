import { Archive, Check } from "lucide-react";
import { dateShort } from "@/lib/format";
import { LIFECYCLE, type CampaignDetail } from "@/lib/queries/campaign";
import { cn } from "@/lib/utils";

const STAMP: Record<string, keyof CampaignDetail["timeline"]> = {
  draft: "created_at",
  open: "opened_at",
  funding: "funding_started_at",
  locked: "locked_at",
  review: "review_started_at",
  published: "published_at",
};

/** Draft to Published, with the stage you are in marked and the date each stage began. */
export function LifecycleStepper({ status, timeline }: { status: string; timeline: CampaignDetail["timeline"] }) {
  const archived = status === "archived";
  const last = LIFECYCLE.length - 1;
  const current = archived ? last : Math.max(0, LIFECYCLE.findIndex((s) => s.key === status));
  // Archived before publishing: the last step shows where the campaign ended instead of a tick.
  const archivedEarly = archived && !timeline.published_at;
  // An archived campaign ticks only the stages it really reached, going by its timeline.
  const done = LIFECYCLE.map((s, i) => (archived ? !(archivedEarly && i === last) && !!timeline[STAMP[s.key]] : i < current));
  return (
    <ol className="grid grid-cols-6 gap-1" aria-label="Campaign stages">
      {LIFECYCLE.map((s, i) => {
        const marker = archivedEarly && i === last;
        const isCurrent = i === current && !archived;
        const stamp = marker ? timeline.archived_at : timeline[STAMP[s.key]];
        return (
          <li key={s.key} className="min-w-0" aria-current={isCurrent ? "step" : undefined}>
            <div className="flex items-center">
              <span
                className={cn(
                  "flex size-6 shrink-0 items-center justify-center rounded-full border text-[11px] font-semibold",
                  done[i] && "border-primary bg-primary text-on-fill",
                  isCurrent && "border-primary bg-surface text-link ring-4 ring-primary/15",
                  marker && "border-line-strong bg-surface-3 text-fg-muted",
                  !done[i] && !isCurrent && !marker && "border-line-strong bg-surface text-fg-subtle",
                )}
                aria-hidden
              >
                {marker ? <Archive className="size-3.5" /> : done[i] ? <Check className="size-3.5" strokeWidth={3} /> : i + 1}
              </span>
              {i < last && <span className={cn("ml-1 h-0.5 flex-1 rounded-full", done[i] && (done[i + 1] || i + 1 === current) ? "bg-primary" : "bg-line")} aria-hidden />}
            </div>
            <div className={cn("mt-1.5 truncate pr-1 text-[12.5px] font-medium", isCurrent ? "text-fg" : "text-fg-muted")}>
              {marker ? "Archived" : s.label}
              <span className="sr-only">{marker ? " (archived before the results were published)" : done[i] ? " (done)" : isCurrent ? " (current stage)" : " (not reached yet)"}</span>
            </div>
            <div className="num hidden truncate text-[11.5px] text-fg-subtle sm:block">{(done[i] || isCurrent || marker) && stamp ? dateShort(stamp) : " "}</div>
          </li>
        );
      })}
    </ol>
  );
}
