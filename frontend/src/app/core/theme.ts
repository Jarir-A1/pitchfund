import { DOCUMENT, Injectable, computed, inject, signal } from '@angular/core';

export type ThemeChoice = 'light' | 'dark' | 'system';
const KEY = 'pitchfund.theme';
const DARK_QUERY = '(prefers-color-scheme: dark)';

/**
 * One theme state for the whole page, so the top bar button and the account menu always
 * agree. The inline script in index.html sets <html data-theme> before the first paint;
 * this service keeps it in step with the stored choice, the OS setting and other tabs.
 */
@Injectable({ providedIn: 'root' })
export class ThemeService {
  private readonly doc = inject(DOCUMENT);
  readonly choice = signal<ThemeChoice>(this.readChoice());
  private readonly systemDark = signal(this.doc.defaultView?.matchMedia(DARK_QUERY).matches ?? false);
  readonly resolved = computed<'light' | 'dark'>(() => {
    const c = this.choice();
    return c === 'system' ? (this.systemDark() ? 'dark' : 'light') : c;
  });

  constructor() {
    const win = this.doc.defaultView;
    // The OS switched between light and dark: follow it when the choice is "system".
    win?.matchMedia(DARK_QUERY).addEventListener('change', (e) => {
      this.systemDark.set(e.matches);
      this.apply();
    });
    // Another tab changed the theme.
    win?.addEventListener('storage', (e) => {
      if (e.key === KEY || e.key === null) {
        this.choice.set(this.readChoice());
        this.apply();
      }
    });
    this.apply();
  }

  set(next: ThemeChoice): void {
    try {
      localStorage.setItem(KEY, next);
    } catch {
      /* storage unavailable: the choice still applies until the page is reloaded */
    }
    this.crossFade(() => {
      this.choice.set(next);
      this.apply();
    });
  }

  toggle(): void {
    this.set(this.resolved() === 'dark' ? 'light' : 'dark');
  }

  /**
   * Runs a theme change as a short cross-fade (View Transitions, styles.css "pf-theme-vt") where
   * the browser supports it and the person has not asked for reduced motion. Otherwise, or if
   * anything goes wrong, the change simply applies at once.
   */
  private crossFade(change: () => void): void {
    const doc = this.doc as Document & { startViewTransition?: (cb: () => void) => { finished: Promise<void> } };
    const reduce = doc.defaultView?.matchMedia('(prefers-reduced-motion: reduce)').matches ?? true;
    if (!doc.startViewTransition || reduce || doc.visibilityState !== 'visible') {
      change();
      return;
    }
    const root = doc.documentElement;
    root.classList.add('pf-theme-vt');
    try {
      const vt = doc.startViewTransition(change);
      vt.finished.finally(() => root.classList.remove('pf-theme-vt')).catch(() => undefined);
    } catch {
      root.classList.remove('pf-theme-vt');
      change();
    }
  }

  private apply(): void {
    this.doc.documentElement.setAttribute('data-theme', this.resolved());
  }

  private readChoice(): ThemeChoice {
    try {
      const value = localStorage.getItem(KEY);
      if (value === 'light' || value === 'dark' || value === 'system') return value;
    } catch {
      /* private mode: fall back to the OS setting */
    }
    return 'system';
  }
}
