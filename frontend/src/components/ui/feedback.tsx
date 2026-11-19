"use client";

import { CircleAlert, CircleCheck, Info, TriangleAlert, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

export function Spinner({ size = 16, className }: { size?: number; className?: string }) {
  return (
    <svg
      className={cn("animate-spin text-current", className)}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      role="status"
      aria-label="Loading"
    >
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.2" strokeWidth="3" />
      <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("animate-pulse rounded-[var(--r)] bg-surface-3", className)} aria-hidden />;
}

type Tone = "neutral" | "info" | "success" | "warning" | "danger" | "primary" | "ai" | "funding" | "award";

const toneStyles: Record<Tone, { box: string; icon: string; Icon: LucideIcon }> = {
  neutral: { box: "bg-surface-2 border-line", icon: "text-fg-muted", Icon: Info },
  info: { box: "bg-info-soft border-info-line", icon: "text-info", Icon: Info },
  primary: { box: "bg-primary-soft border-primary-line", icon: "text-link", Icon: Info },
  success: { box: "bg-success-soft border-success-line", icon: "text-success", Icon: CircleCheck },
  funding: { box: "bg-funding-soft border-funding-line", icon: "text-funding", Icon: CircleCheck },
  warning: { box: "bg-warning-soft border-warning-line", icon: "text-warning", Icon: TriangleAlert },
  danger: { box: "bg-danger-soft border-danger-line", icon: "text-danger", Icon: CircleAlert },
  ai: { box: "bg-ai-soft border-ai-line", icon: "text-ai", Icon: Info },
  award: { box: "bg-award-soft border-award-line", icon: "text-award", Icon: Info },
};

/** An inline message. Use a title for the key sentence and children for detail. */
export function Notice({
  tone = "neutral",
  title,
  children,
  icon,
  action,
  className,
}: {
  tone?: Tone;
  title?: ReactNode;
  children?: ReactNode;
  icon?: LucideIcon;
  action?: ReactNode;
  className?: string;
}) {
  const style = toneStyles[tone];
  const Icon = icon ?? style.Icon;
  return (
    <div
      className={cn("flex gap-3 rounded-[var(--r-lg)] border px-3.5 py-3 text-[13.5px] leading-snug", style.box, className)}
      role={tone === "danger" || tone === "warning" ? "alert" : undefined}
    >
      <Icon className={cn("mt-[1px] size-4 shrink-0", style.icon)} aria-hidden />
      <div className="min-w-0 flex-1">
        {title && <div className="font-semibold text-fg">{title}</div>}
        {children && <div className={cn("text-fg-muted", title && "mt-0.5")}>{children}</div>}
      </div>
      {action && <div className="shrink-0 self-center">{action}</div>}
    </div>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  children,
  action,
  className,
  compact,
}: {
  icon?: LucideIcon;
  title: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
  compact?: boolean;
}) {
  return (
    <div className={cn("flex flex-col items-center text-center", compact ? "px-4 py-8" : "px-6 py-14", className)}>
      {Icon && (
        <div className="mb-3 flex size-10 items-center justify-center rounded-full border border-line bg-surface-2 text-fg-subtle">
          <Icon className="size-5" aria-hidden />
        </div>
      )}
      <h3 className="text-[15px] font-semibold">{title}</h3>
      {children && <p className="mt-1 max-w-[52ch] text-[13.5px] text-fg-muted">{children}</p>}
      {action && <div className="mt-4 flex flex-wrap justify-center gap-2">{action}</div>}
    </div>
  );
}

/** Live progress lines for long AI operations (judging, coaching). */
export function ProgressLines({ lines, active }: { lines: { text: string; state: "done" | "active" | "pending" | "error" }[]; active?: boolean }) {
  return (
    <ol className="space-y-1.5 font-mono text-[12.5px]" aria-live="polite">
      {lines.map((line, i) => (
        <li
          key={`${i}-${line.text}`}
          className={cn(
            "flex items-start gap-2",
            line.state === "done" && "text-fg-muted",
            line.state === "pending" && "text-fg-subtle",
            line.state === "error" && "text-danger",
            line.state === "active" && "text-fg",
          )}
        >
          <span className="mt-[3px] inline-flex size-3 items-center justify-center">
            {line.state === "active" && active ? (
              <Spinner size={11} />
            ) : line.state === "done" ? (
              <CircleCheck className="size-3 text-success" aria-hidden />
            ) : line.state === "error" ? (
              <CircleAlert className="size-3" aria-hidden />
            ) : (
              <span className="size-1.5 rounded-full bg-current opacity-50" />
            )}
          </span>
          <span className="min-w-0 flex-1 break-words">{line.text}</span>
        </li>
      ))}
    </ol>
  );
}
