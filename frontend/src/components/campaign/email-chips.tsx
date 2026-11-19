"use client";

import { X } from "lucide-react";
import { useId, useRef, useState, type ClipboardEvent, type KeyboardEvent } from "react";
import { Field } from "@/components/ui/field";
import { cn } from "@/lib/utils";

const EMAIL = /^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+$/;

export function isEmail(value: string): boolean {
  return EMAIL.test(value);
}

/**
 * Type or paste emails. Enter, comma, semicolon, space or leaving the field turns the text into a chip.
 * Backspace on an empty field removes the last chip. The first chip is marked as the team lead.
 */
export function EmailChipInput({
  value,
  onChange,
  label,
  hint,
  error,
  max = 10,
  markLead,
  placeholder = "name@university.edu",
}: {
  value: string[];
  onChange: (next: string[]) => void;
  label: string;
  hint?: string;
  error?: string | null;
  max?: number;
  markLead?: boolean;
  placeholder?: string;
}) {
  const id = useId();
  const [draft, setDraft] = useState("");
  const input = useRef<HTMLInputElement>(null);

  function commit(raw: string) {
    const parts = raw
      .split(/[\s,;]+/)
      .map((p) => p.trim().toLowerCase())
      .filter(Boolean);
    if (!parts.length) return;
    const next = [...value];
    for (const p of parts) if (!next.includes(p) && next.length < max) next.push(p);
    onChange(next);
    setDraft("");
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Enter" || e.key === ",") {
      e.preventDefault();
      commit(draft);
    } else if (e.key === "Backspace" && draft === "" && value.length) {
      onChange(value.slice(0, -1));
    }
  }

  function onPaste(e: ClipboardEvent<HTMLInputElement>) {
    const text = e.clipboardData.getData("text");
    if (/[\s,;]/.test(text.trim())) {
      e.preventDefault();
      commit(text);
    }
  }

  return (
    <Field label={label} hint={hint ?? `Press Enter or comma after each email. ${markLead ? "The first email is the team lead. " : ""}Up to ${max}.`} error={error} htmlFor={id}>
      <div
        onClick={() => input.current?.focus()}
        className={cn(
          "flex min-h-9 flex-wrap items-center gap-1.5 rounded-[var(--r)] border bg-surface px-2 py-1.5 shadow-1",
          "focus-within:border-focus focus-within:ring-[3px] focus-within:ring-focus/20",
          error ? "border-danger" : "border-line-strong",
        )}
      >
        {value.map((email, i) => {
          const ok = isEmail(email);
          return (
            <span
              key={email}
              className={cn(
                "inline-flex h-6 max-w-full items-center gap-1 rounded-[var(--r-sm)] border pl-2 pr-0.5 text-[12.5px]",
                ok ? "border-line bg-surface-3 text-fg" : "border-danger-line bg-danger-soft text-danger",
              )}
            >
              <span className="truncate">{email}</span>
              {markLead && i === 0 && <span className="rounded-[3px] bg-primary-soft px-1 text-[10.5px] font-semibold uppercase tracking-wide text-link">Lead</span>}
              {!ok && <span className="sr-only"> (not a valid email)</span>}
              <button
                type="button"
                onClick={(ev) => {
                  ev.stopPropagation();
                  onChange(value.filter((v) => v !== email));
                  input.current?.focus();
                }}
                className="inline-flex size-5 items-center justify-center rounded-[3px] text-fg-subtle hover:bg-line hover:text-fg"
                aria-label={`Remove ${email}`}
              >
                <X className="size-3" />
              </button>
            </span>
          );
        })}
        <input
          ref={input}
          id={id}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          onBlur={() => commit(draft)}
          placeholder={value.length ? "" : placeholder}
          disabled={value.length >= max}
          autoComplete="off"
          inputMode="email"
          className="min-w-[160px] flex-1 border-0 bg-transparent py-0.5 text-[14px] text-fg outline-none placeholder:text-fg-subtle"
          aria-describedby={error ? `${id}-error` : `${id}-hint`}
        />
      </div>
    </Field>
  );
}
