"use client";

import { Check, Copy } from "lucide-react";
import { useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { errorMessage } from "@/lib/api";
import { cn } from "@/lib/utils";

export async function copyText(text: string, what = "Copied") {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(`${what} to the clipboard.`);
    return true;
  } catch {
    toast.error("Could not copy. Select the text and copy it by hand.");
    return false;
  }
}

/** A code or link with a copy button next to it. */
export function CopyChip({ value, label, mono = true, className }: { value: string; label: string; mono?: boolean; className?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      onClick={async () => {
        if (await copyText(value, label)) {
          setDone(true);
          setTimeout(() => setDone(false), 1600);
        }
      }}
      className={cn(
        "inline-flex h-7 items-center gap-1.5 rounded-[var(--r)] border border-line bg-surface px-2 text-[12.5px] text-fg hover:bg-surface-3",
        mono && "font-mono",
        className,
      )}
      aria-label={`Copy ${label}`}
    >
      <span className="truncate">{value}</span>
      {done ? <Check className="size-3.5 text-success" aria-hidden /> : <Copy className="size-3.5 text-fg-subtle" aria-hidden />}
    </button>
  );
}

export function QueryError({ error, onRetry, title = "We could not load this" }: { error: unknown; onRetry?: () => void; title?: string }) {
  return (
    <Notice
      tone="danger"
      title={title}
      action={onRetry ? <Button size="sm" variant="secondary" onClick={onRetry}>Try again</Button> : undefined}
    >
      {errorMessage(error)}
    </Notice>
  );
}

export function PanelSkeleton({ rows = 4 }: { rows?: number }) {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }).map((_, i) => (
        <Skeleton key={i} className="h-12 w-full" />
      ))}
    </div>
  );
}

/** A small label above a block of controls inside a card. */
export function Group({ title, description, children }: { title: ReactNode; description?: ReactNode; children: ReactNode }) {
  return (
    <section className="grid gap-4 border-b border-line py-5 first:pt-0 last:border-b-0 last:pb-0 lg:grid-cols-[240px_minmax(0,1fr)] lg:gap-8">
      <div>
        <h3 className="text-[14px] font-semibold">{title}</h3>
        {description && <p className="mt-1 text-[13px] leading-relaxed text-fg-muted">{description}</p>}
      </div>
      <div className="min-w-0 space-y-4">{children}</div>
    </section>
  );
}
