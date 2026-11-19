import type { HTMLAttributes, ReactNode, TdHTMLAttributes, ThHTMLAttributes } from "react";
import { cn, clamp } from "@/lib/utils";

/* ----------------------------------------------------------------------------- Stat */
export function Stat({
  label,
  value,
  hint,
  tone,
  size = "md",
  className,
  flashKey,
}: {
  label: ReactNode;
  value: ReactNode;
  hint?: ReactNode;
  tone?: "default" | "primary" | "funding" | "award" | "ai" | "danger";
  size?: "sm" | "md" | "lg";
  className?: string;
  /** Change this value to trigger the live-update highlight. */
  flashKey?: string | number;
}) {
  const toneClass = {
    default: "text-fg",
    primary: "text-link",
    funding: "text-funding",
    award: "text-award",
    ai: "text-ai",
    danger: "text-danger",
  }[tone ?? "default"];
  const sizeClass = { sm: "text-[17px]", md: "text-[22px]", lg: "text-[28px]" }[size];
  return (
    <div className={cn("min-w-0", className)}>
      <div className="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">{label}</div>
      <div key={flashKey} className={cn("num mt-1 font-semibold leading-none tracking-tight", sizeClass, toneClass, flashKey !== undefined && "flash")}>
        {value}
      </div>
      {hint && <div className="mt-1.5 text-[12.5px] text-fg-muted">{hint}</div>}
    </div>
  );
}

/** A row of stats separated by hairlines (denser and calmer than boxed tiles). */
export function StatRow({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cn("grid grid-cols-2 gap-x-6 gap-y-5 sm:flex sm:flex-wrap sm:gap-0 sm:divide-x sm:divide-line [&>*]:sm:px-6 [&>*:first-child]:sm:pl-0", className)}>
      {children}
    </div>
  );
}

/* ----------------------------------------------------------------------------- Meter */
export function Meter({
  value,
  max,
  tone = "primary",
  size = "md",
  label,
  showValue,
  className,
}: {
  value: number;
  max: number;
  tone?: "primary" | "funding" | "award" | "ai" | "warning" | "danger" | "neutral";
  size?: "sm" | "md" | "lg";
  label?: string;
  showValue?: ReactNode;
  className?: string;
}) {
  const pct = max > 0 ? clamp((value / max) * 100, 0, 100) : 0;
  const fill = {
    primary: "bg-primary",
    funding: "bg-funding",
    award: "bg-award",
    ai: "bg-ai",
    warning: "bg-warning",
    danger: "bg-danger",
    neutral: "bg-fg-subtle",
  }[tone];
  const height = { sm: "h-1.5", md: "h-2", lg: "h-2.5" }[size];
  return (
    <div className={cn("w-full", className)}>
      <div
        className={cn("w-full overflow-hidden rounded-full bg-surface-3", height)}
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={max}
        aria-valuenow={value}
      >
        <div className={cn("h-full rounded-full transition-[width] duration-500 ease-out", fill)} style={{ width: `${pct}%` }} />
      </div>
      {showValue && <div className="mt-1.5 flex justify-between text-[12px] text-fg-muted">{showValue}</div>}
    </div>
  );
}

/** Ten-segment meter: filled = already invested, highlighted = the amount being added. */
export function CapMeter({ current, adding = 0, cap, segments = 10 }: { current: number; adding?: number; cap: number; segments?: number }) {
  const per = cap / segments;
  const on = Math.round(current / per);
  const extra = Math.max(0, Math.round((current + adding) / per) - on);
  return (
    <div className="flex gap-1" aria-hidden>
      {Array.from({ length: segments }).map((_, i) => (
        <span
          key={i}
          className={cn(
            "h-2 flex-1 rounded-[2px] transition-colors duration-150",
            i < on ? "bg-primary" : i < on + extra ? "bg-funding" : "bg-surface-3",
          )}
        />
      ))}
    </div>
  );
}

/* ----------------------------------------------------------------------------- Key/value */
export function KeyValue({ items, className, dense }: { items: { label: ReactNode; value: ReactNode }[]; className?: string; dense?: boolean }) {
  return (
    <dl className={cn("grid grid-cols-[minmax(120px,40%)_1fr] text-[13.5px]", dense ? "gap-y-2" : "gap-y-3", className)}>
      {items.map((item, i) => (
        <div key={i} className="contents">
          <dt className="pr-4 text-fg-muted">{item.label}</dt>
          <dd className="min-w-0 text-fg">{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/* ----------------------------------------------------------------------------- Table */
export function TableWrap({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("w-full overflow-x-auto", className)}>{children}</div>;
}

export function Table({ className, children, ...props }: HTMLAttributes<HTMLTableElement>) {
  return (
    <table className={cn("w-full border-collapse text-[13.5px]", className)} {...props}>
      {children}
    </table>
  );
}

export function Th({ className, numeric, children, ...props }: ThHTMLAttributes<HTMLTableCellElement> & { numeric?: boolean }) {
  return (
    <th
      className={cn(
        "sticky top-0 z-[1] whitespace-nowrap border-b border-line bg-surface-2 px-3 py-2 text-left text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle first:pl-4 last:pr-4 sm:first:pl-5 sm:last:pr-5",
        numeric && "text-right",
        className,
      )}
      {...props}
    >
      {children}
    </th>
  );
}

export function Td({ className, numeric, children, ...props }: TdHTMLAttributes<HTMLTableCellElement> & { numeric?: boolean }) {
  return (
    <td
      className={cn(
        "border-b border-line px-3 py-2.5 align-middle first:pl-4 last:pr-4 sm:first:pl-5 sm:last:pr-5",
        numeric && "num text-right",
        className,
      )}
      {...props}
    >
      {children}
    </td>
  );
}

export function Tr({ className, interactive, selected, children, ...props }: HTMLAttributes<HTMLTableRowElement> & { interactive?: boolean; selected?: boolean }) {
  return (
    <tr
      className={cn(
        "last:[&>td]:border-b-0",
        interactive && "cursor-pointer hover:bg-surface-2",
        selected && "bg-primary-soft/60",
        className,
      )}
      {...props}
    >
      {children}
    </tr>
  );
}
