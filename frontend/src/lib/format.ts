import { differenceInCalendarDays, format, formatDistanceToNowStrict, isValid, parseISO } from "date-fns";

/** Virtual dollars. Never real money (IR 1.5.3), so the symbol is V$. */
export function money(value: number | null | undefined, opts: { compact?: boolean } = {}): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  if (opts.compact && Math.abs(value) >= 10_000) {
    return `V$${new Intl.NumberFormat("en-MY", { notation: "compact", maximumFractionDigits: 1 }).format(value)}`;
  }
  return `V$${new Intl.NumberFormat("en-MY").format(Math.round(value))}`;
}

export function num(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return new Intl.NumberFormat("en-MY", { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value);
}

export function pct(part: number, whole: number, digits = 0): string {
  if (!whole) return "0%";
  return `${num((part / whole) * 100, digits)}%`;
}

function toDate(value: string | Date | null | undefined): Date | null {
  if (!value) return null;
  const d = typeof value === "string" ? parseISO(value) : value;
  return isValid(d) ? d : null;
}

export function date(value: string | Date | null | undefined): string {
  const d = toDate(value);
  return d ? format(d, "d MMM yyyy") : "—";
}

export function dateShort(value: string | Date | null | undefined): string {
  const d = toDate(value);
  return d ? format(d, "d MMM") : "—";
}

export function dateTime(value: string | Date | null | undefined): string {
  const d = toDate(value);
  return d ? format(d, "d MMM yyyy, HH:mm") : "—";
}

export function time(value: string | Date | null | undefined): string {
  const d = toDate(value);
  return d ? format(d, "HH:mm") : "—";
}

export function relative(value: string | Date | null | undefined): string {
  const d = toDate(value);
  return d ? `${formatDistanceToNowStrict(d)} ago` : "—";
}

export function daysLeft(value: string | Date | null | undefined): number | null {
  const d = toDate(value);
  return d ? differenceInCalendarDays(d, new Date()) : null;
}

export function score(value: number | null | undefined, max?: number | null): string {
  if (value === null || value === undefined) return "—";
  const s = Number.isInteger(value) ? String(value) : value.toFixed(1);
  return max ? `${s}/${Number.isInteger(max) ? max : max.toFixed(1)}` : s;
}
