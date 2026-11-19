"use client";

import { Eye, EyeOff, KeyRound } from "lucide-react";
import { useState, type ComponentProps } from "react";
import { Input } from "@/components/ui/field";

/** Password field with a show/hide toggle. */
export function PasswordInput(props: Omit<ComponentProps<typeof Input>, "type" | "leading" | "trailing">) {
  const [show, setShow] = useState(false);
  return (
    <Input
      {...props}
      type={show ? "text" : "password"}
      leading={<KeyRound />}
      trailing={
        <button
          type="button"
          onClick={() => setShow((v) => !v)}
          className="inline-flex size-8 items-center justify-center rounded-[var(--r)] text-fg-subtle hover:text-fg"
          aria-label={show ? "Hide password" : "Show password"}
        >
          {show ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
        </button>
      }
    />
  );
}

export const PASSWORD_HINT = "At least 8 characters, with letters and numbers.";

/** Local check that mirrors the server rule, so people see the problem before submitting. */
export function passwordProblem(p: string): string | null {
  if (p.length < 8) return "Use at least 8 characters.";
  if (!/[a-zA-Z]/.test(p) || !/\d/.test(p)) return "Use a mix of letters and numbers.";
  return null;
}
