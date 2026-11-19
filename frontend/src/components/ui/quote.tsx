import { Quote as QuoteIcon } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/**
 * A verbatim quotation with its source - the visual unit of "evidence" in PitchFund.
 * Rubric quotes and proposal quotes use different rule colours so a lecturer can tell
 * them apart at a glance (IR Figure 55, award review console).
 */
export function QuoteBlock({
  source,
  children,
  meta,
  tone = "rubric",
  className,
}: {
  source: ReactNode;
  children: ReactNode;
  meta?: ReactNode;
  tone?: "rubric" | "proposal" | "brief" | "draft";
  className?: string;
}) {
  const rule = { rubric: "border-l-primary", proposal: "border-l-award", brief: "border-l-info", draft: "border-l-funding" }[tone];
  return (
    <figure className={cn("rounded-r-[var(--r)] border-l-[3px] bg-surface-2 py-2 pl-3 pr-3", rule, className)}>
      <figcaption className="mb-1 flex items-center gap-1.5 text-[11.5px] font-medium uppercase tracking-[0.05em] text-fg-subtle">
        <QuoteIcon className="size-3" aria-hidden />
        {source}
        {meta && <span className="ml-auto normal-case tracking-normal text-fg-subtle">{meta}</span>}
      </figcaption>
      <blockquote className="quote text-fg">{children}</blockquote>
    </figure>
  );
}

/**
 * Shows `text` with the given [start, end) character ranges highlighted. Used to show a
 * quotation in the context of the proposal, located by its stored character offsets.
 * `window` limits the output to the neighbourhood of the highlights.
 */
export function HighlightedText({
  text,
  ranges,
  window,
  className,
}: {
  text: string;
  ranges: { start: number; end: number; label?: string }[];
  window?: number;
  className?: string;
}) {
  const sorted = [...ranges].filter((r) => r.end > r.start).sort((a, b) => a.start - b.start);
  let from = 0;
  let to = text.length;
  if (window && sorted.length) {
    from = Math.max(0, sorted[0].start - window);
    to = Math.min(text.length, sorted[sorted.length - 1].end + window);
    const space = text.lastIndexOf(" ", from);
    if (from > 0 && space > from - 40) from = space + 1;
  }
  const parts: ReactNode[] = [];
  let cursor = from;
  sorted.forEach((r, i) => {
    const s = Math.max(r.start, cursor);
    if (s >= to) return;
    if (s > cursor) parts.push(text.slice(cursor, s));
    parts.push(
      <mark key={i} className="evidence" title={r.label}>
        {text.slice(s, Math.min(r.end, to))}
      </mark>,
    );
    cursor = Math.min(r.end, to);
  });
  if (cursor < to) parts.push(text.slice(cursor, to));
  return (
    <div className={cn("whitespace-pre-wrap text-[13.5px] leading-relaxed text-fg-muted", className)}>
      {from > 0 && <span className="text-fg-subtle">… </span>}
      {parts}
      {to < text.length && <span className="text-fg-subtle"> …</span>}
    </div>
  );
}
