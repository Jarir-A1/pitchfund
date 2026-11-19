import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export type BadgeTone =
  | "neutral"
  | "primary"
  | "funding"
  | "award"
  | "ai"
  | "danger"
  | "warning"
  | "info"
  | "success"
  | "silver"
  | "bronze"
  | "outline";

const tones: Record<BadgeTone, string> = {
  neutral: "bg-surface-3 text-fg-muted border-line",
  primary: "bg-primary-soft text-link border-primary-line",
  funding: "bg-funding-soft text-funding border-funding-line",
  award: "bg-award-soft text-award border-award-line",
  ai: "bg-ai-soft text-ai border-ai-line",
  danger: "bg-danger-soft text-danger border-danger-line",
  warning: "bg-warning-soft text-warning border-warning-line",
  info: "bg-info-soft text-info border-info-line",
  success: "bg-success-soft text-success border-success-line",
  silver: "bg-silver-soft text-silver border-line",
  bronze: "bg-bronze-soft text-bronze border-line",
  outline: "bg-transparent text-fg-muted border-line-strong",
};

export function Badge({
  tone = "neutral",
  dot,
  live,
  icon,
  children,
  className,
  title,
}: {
  tone?: BadgeTone;
  dot?: boolean;
  live?: boolean;
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex h-[22px] items-center gap-1.5 whitespace-nowrap rounded-[var(--r-sm)] border px-1.5 text-[12px] font-medium leading-none [&_svg]:size-3",
        tones[tone],
        className,
      )}
    >
      {live ? <span className="live-dot" aria-hidden /> : dot ? <span className="size-1.5 rounded-full bg-current" aria-hidden /> : null}
      {icon}
      {children}
    </span>
  );
}

/** Campaign lifecycle states (IR Figure 3) with consistent colours everywhere. */
export const STATUS_META: Record<string, { label: string; tone: BadgeTone; hint: string }> = {
  draft: { label: "Draft", tone: "neutral", hint: "The lecturer is setting up the campaign." },
  open: { label: "Open", tone: "info", hint: "Teams upload and revise. The Pitch Coach is active." },
  funding: { label: "Funding", tone: "funding", hint: "Investment window. Funding updates live." },
  locked: { label: "Locked", tone: "warning", hint: "Submissions are frozen. The AI Judge can run." },
  review: { label: "In review", tone: "ai", hint: "The lecturer is auditing the cited evidence." },
  published: { label: "Published", tone: "award", hint: "Awards are confirmed and announced." },
  archived: { label: "Archived", tone: "outline", hint: "Read-only record of the semester." },
};

export function StatusBadge({ status, className }: { status: string; className?: string }) {
  const meta = STATUS_META[status] ?? { label: status, tone: "neutral" as BadgeTone, hint: "" };
  return (
    <Badge tone={meta.tone} live={status === "funding"} dot={status !== "funding"} className={className} title={meta.hint}>
      {meta.label}
    </Badge>
  );
}

export function AwardBadge({ award }: { award: string | null | undefined }) {
  if (!award) return <span className="text-[12px] text-fg-subtle">—</span>;
  if (award === "1st") return <Badge tone="award">1st place</Badge>;
  if (award === "2nd") return <Badge tone="silver">2nd place</Badge>;
  if (award === "3rd") return <Badge tone="bronze">3rd place</Badge>;
  if (award === "funding_prize") return <Badge tone="funding">Funding prize</Badge>;
  return <Badge>{award}</Badge>;
}
