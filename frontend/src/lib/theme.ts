"use client";

import { useSyncExternalStore } from "react";

export type ThemeChoice = "light" | "dark" | "system";
const KEY = "pitchfund.theme";

/** Inline script for <head>: sets data-theme before first paint (no flash). */
export const THEME_INIT_SCRIPT = `(function(){try{var c=localStorage.getItem('${KEY}')||'system';var d=c==='dark'||(c==='system'&&window.matchMedia('(prefers-color-scheme: dark)').matches);document.documentElement.setAttribute('data-theme',d?'dark':'light');}catch(e){document.documentElement.setAttribute('data-theme','light');}})();`;

type ThemeState = { choice: ThemeChoice; resolved: "light" | "dark" };

const DARK_QUERY = "(prefers-color-scheme: dark)";

function resolve(choice: ThemeChoice): "light" | "dark" {
  if (choice === "system") {
    return typeof window !== "undefined" && window.matchMedia(DARK_QUERY).matches ? "dark" : "light";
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

/*
 * One theme store for the whole page, so every useTheme() caller (the top bar button,
 * the account menu) shows the same state. The resolved theme is read from <html data-theme>,
 * which THEME_INIT_SCRIPT sets before the first paint.
 */
const SERVER_STATE: ThemeState = { choice: "system", resolved: "light" };
const listeners = new Set<() => void>();
let storedChoice: ThemeChoice | null = null; // read from storage on first use in the browser
let snapshot: ThemeState = SERVER_STATE;
let media: MediaQueryList | null = null;

function currentChoice(): ThemeChoice {
  if (storedChoice === null) storedChoice = readChoice();
  return storedChoice;
}

function currentResolved(): "light" | "dark" {
  return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
}

/** Returns the same object until something changes, as useSyncExternalStore requires. */
function getSnapshot(): ThemeState {
  const next = currentChoice();
  const resolved = currentResolved();
  if (snapshot.choice !== next || snapshot.resolved !== resolved) snapshot = { choice: next, resolved };
  return snapshot;
}

function getServerSnapshot(): ThemeState {
  return SERVER_STATE;
}

function apply(next: ThemeChoice) {
  storedChoice = next;
  document.documentElement.setAttribute("data-theme", resolve(next));
  for (const listener of listeners) listener();
}

/** The OS switched between light and dark: follow it when the choice is "system". */
function onSystemChange() {
  if (currentChoice() === "system") apply("system");
}

/** Another tab changed the theme. */
function onStorage(e: StorageEvent) {
  if (e.key === KEY || e.key === null) apply(readChoice());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  if (listeners.size === 1) {
    media = window.matchMedia(DARK_QUERY);
    media.addEventListener("change", onSystemChange);
    window.addEventListener("storage", onStorage);
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) {
      media?.removeEventListener("change", onSystemChange);
      media = null;
      window.removeEventListener("storage", onStorage);
    }
  };
}

function set(next: ThemeChoice) {
  try {
    localStorage.setItem(KEY, next);
  } catch {
    /* ignore: the choice still applies until the page is reloaded */
  }
  apply(next);
}

function toggle() {
  set(currentResolved() === "dark" ? "light" : "dark");
}

export function useTheme() {
  const { choice, resolved } = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
  return { choice, resolved, set, toggle };
}
