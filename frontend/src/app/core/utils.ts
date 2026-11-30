import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

/** Merge class names, letting later Tailwind utilities override earlier ones. */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

export function initials(name: string | null | undefined): string {
  if (!name) return '?';
  const parts = name
    .replace(/^(dr|mr|ms|mrs|prof|ts)\.?\s+/i, '')
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (parts.length === 0) return '?';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

/** Deterministic small integer from a string (used for identity colours). */
export function hashIndex(value: string, buckets = 8): number {
  let h = 0;
  for (let i = 0; i < value.length; i++) h = (h * 31 + value.charCodeAt(i)) >>> 0;
  return h % buckets;
}

export function pluralize(count: number, singular: string, plural?: string): string {
  return `${count} ${count === 1 ? singular : (plural ?? `${singular}s`)}`;
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export type UploadRule = {
  /** Allowed file extensions, with or without the dot (".pdf" or "pdf"), any case. */
  extensions: readonly string[];
  maxMb: number;
  /** What the file is, for the message: "proposal", "rubric". */
  what: string;
};

/**
 * Checks a chosen file against the server's rules before any bytes are sent, so a person gets a
 * clear message at once instead of waiting for the upload to finish and fail with a 413.
 * The server checks again (and checks the real content); this is only a faster, friendlier gate.
 * Returns the message to show, or null when the file may be uploaded.
 */
export function checkUpload(file: File, rule: UploadRule): string | null {
  const allowed = rule.extensions.map((e) => (e.startsWith('.') ? e : `.${e}`).toLowerCase());
  const dot = file.name.lastIndexOf('.');
  const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : '';
  if (!allowed.includes(ext)) {
    const list = allowed.map((e) => e.slice(1).toUpperCase()).join(', ');
    return `Upload the ${rule.what} as one of these file types: ${list}. "${file.name}" is not one of them.`;
  }
  if (file.size === 0) return `"${file.name}" is empty. Choose the file again.`;
  if (file.size > rule.maxMb * 1024 * 1024) {
    const mb = file.size / 1024 / 1024;
    return `The ${rule.what} must be ${rule.maxMb} MB or smaller. "${file.name}" is ${mb.toFixed(1)} MB.`;
  }
  return null;
}
