import { Check } from "lucide-react";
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
  const current = archived ? LIFECYCLE.length - 1 : Math.max(0, LIFECYCLE.findIndex((s) => s.key === status));
  return (
    <ol className="grid grid-cols-6 gap-1" aria-label="Campaign stages">
      {LIFECYCLE.map((s, i) => {
        const done = i < current || (archived && i <= current);
        const isCurrent = i === current && !archived;
        const stamp = timeline[STAMP[s.key]];
        return (
          <li key={s.key} className="min-w-0" aria-current={isCurrent ? "step" : undefined}>
            <div className="flex items-center">
              <span
                className={cn(
                  "flex size-6 shrink-0 items-center justify-center rounded-full border text-[11px] font-semibold",
                  done && "border-primary bg-primary text-on-fill",
                  isCurrent && "border-primary bg-surface text-link ring-4 ring-primary/15",
                  !done && !isCurrent && "border-line-strong bg-surface text-fg-subtle",
                )}
                aria-hidden
              >
                {done ? <Check className="size-3.5" strokeWidth={3} /> : i + 1}
              </span>
              {i < LIFECYCLE.length - 1 && <span className={cn("ml-1 h-0.5 flex-1 rounded-full", i < current ? "bg-primary" : "bg-line")} aria-hidden />}
            </div>
            <div className={cn("mt-1.5 truncate pr-1 text-[12.5px] font-medium", isCurrent ? "text-fg" : "text-fg-muted")}>
              {s.label}
              <span className="sr-only">{done ? " (done)" : isCurrent ? " (current stage)" : " (not reached yet)"}</span>
            </div>
            <div className="num hidden truncate text-[11.5px] text-fg-subtle sm:block">{(done || isCurrent) && stamp ? dateShort(stamp) : " "}</div>
          </li>
        );
      })}
    </ol>
  );
}
