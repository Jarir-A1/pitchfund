import { cn, hashIndex, initials } from "@/lib/utils";

const sizes = {
  xs: "size-6 text-[10px]",
  sm: "size-7 text-[11px]",
  md: "size-9 text-[12.5px]",
  lg: "size-12 text-[15px]",
  xl: "size-16 text-[20px]",
};

/** Person avatar: initials on a neutral tile. */
export function Avatar({ name, size = "md", className }: { name: string; size?: keyof typeof sizes; className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 select-none items-center justify-center rounded-full border border-line bg-surface-3 font-semibold text-fg-muted",
        sizes[size],
        className,
      )}
      aria-hidden
    >
      {initials(name)}
    </span>
  );
}

/**
 * Team identity mark: a solid tile in one of eight muted identity colours, showing the
 * team's initials - or its code (T04) when names are anonymised (FR19).
 */
export function TeamMark({
  name,
  code,
  colorIndex,
  anonymised,
  size = "md",
  className,
}: {
  name: string;
  code?: string | null;
  colorIndex?: number | null;
  anonymised?: boolean;
  size?: keyof typeof sizes;
  className?: string;
}) {
  const index = colorIndex ?? hashIndex(name);
  const label = anonymised && code ? code : initials(name);
  return (
    <span
      className={cn(
        "inline-flex shrink-0 select-none items-center justify-center rounded-[var(--r)] font-semibold tracking-tight text-white",
        sizes[size],
        className,
      )}
      style={{ background: `var(--team-${((index % 8) + 8) % 8})` }}
      aria-hidden
    >
      {label}
    </span>
  );
}
