"use client";

import { useCallback, useEffect, useState } from "react";

export type ThemeChoice = "light" | "dark" | "system";
const KEY = "pitchfund.theme";

/** Inline script for <head>: sets data-theme before first paint (no flash). */
export const THEME_INIT_SCRIPT = `(function(){try{var c=localStorage.getItem('${KEY}')||'system';var d=c==='dark'||(c==='system'&&window.matchMedia('(prefers-color-scheme: dark)').matches);document.documentElement.setAttribute('data-theme',d?'dark':'light');}catch(e){document.documentElement.setAttribute('data-theme','light');}})();`;

function resolve(choice: ThemeChoice): "light" | "dark" {
  if (choice === "system") {
    return typeof window !== "undefined" && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return choice;
}

function readChoice(): ThemeChoice {
  try {
    const value = localStorage.getItem(KEY);
    if (value === "light" || value === "dark" || value === "system") return value;
  } catch {
    /* storage unavailable (private mode): fall back to the OS setting */
  }
  return "system";
}

export function useTheme() {
  const [choice, setChoice] = useState<ThemeChoice>("system");
  const [resolved, setResolved] = useState<"light" | "dark">("light");

  useEffect(() => {
    const initial = readChoice();
    // eslint-disable-next-line react-hooks/set-state-in-effect -- syncing with browser storage / navigation after mount (not available during server rendering)
    setChoice(initial);
    setResolved(resolve(initial));
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      if (readChoice() === "system") {
        const next = resolve("system");
        document.documentElement.setAttribute("data-theme", next);
        setResolved(next);
      }
    };
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  const set = useCallback((next: ThemeChoice) => {
    try {
      localStorage.setItem(KEY, next);
    } catch {
      /* ignore */
    }
    const value = resolve(next);
    document.documentElement.setAttribute("data-theme", value);
    setChoice(next);
    setResolved(value);
  }, []);

  const toggle = useCallback(() => set(resolved === "dark" ? "light" : "dark"), [resolved, set]);

  return { choice, resolved, set, toggle };
}
