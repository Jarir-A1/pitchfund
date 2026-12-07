/**
 * The "genie" page transition: a page opened from the sidebar grows out of the link that was
 * clicked, the way a window opens from the dock in macOS. The sidebar link records where it
 * is (primeGenie); the router's view-transition hook (app.config.ts) then sets the origin as
 * CSS variables and a class, and styles.css animates ::view-transition-new(pf-main) from that
 * point. Only on wide screens, where the sidebar is beside the page; any other navigation
 * keeps the gentle fade, and reduced motion turns every page animation off (styles.css).
 */
let pending: { link: HTMLElement; at: number } | null = null;

/** How long a click may take to become a navigation before the origin is forgotten. */
const PRIME_TTL_MS = 1500;
const GENIE_CLASS = 'pf-vt-genie';

/** Called by a sidebar link on click (before the router navigates). */
export function primeGenie(event: MouseEvent): void {
  const link = event.currentTarget;
  if (!(link instanceof HTMLElement) || !window.matchMedia('(min-width: 1024px)').matches) return;
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  pending = { link, at: performance.now() };
}

/**
 * Called once the new page is in the DOM, before its snapshot animates. Returns a cleanup for
 * when the transition finishes, or null when this navigation was not started from the sidebar.
 */
export function applyGenie(): (() => void) | null {
  const primed = pending;
  pending = null;
  if (!primed || performance.now() - primed.at > PRIME_TTL_MS) return null;
  const main = document.querySelector<HTMLElement>('.pf-vt-main');
  if (!main) return null;
  const from = primed.link.getBoundingClientRect();
  const to = main.getBoundingClientRect();
  const root = document.documentElement;
  // The origin, relative to the page area that animates: the centre of the clicked link.
  root.style.setProperty('--pf-genie-x', `${from.left + from.width / 2 - to.left}px`);
  root.style.setProperty('--pf-genie-y', `${from.top + from.height / 2 - to.top}px`);
  root.classList.add(GENIE_CLASS);
  return () => root.classList.remove(GENIE_CLASS);
}
