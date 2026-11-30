import { DestroyRef, afterNextRender, afterRenderEffect, inject } from '@angular/core';

export type IndicatorOptions = {
  /** The positioned element that holds the items and the indicator. */
  container: () => HTMLElement | null | undefined;
  /** The indicator element (class "pf-indicator"), a child of the container. */
  indicator: () => HTMLElement | null | undefined;
  /** Finds the active item inside the container, or null when nothing is active. */
  active: (container: HTMLElement) => HTMLElement | null;
  /** Signals that move the active item (the selected value, the route, the item list). */
  track: () => unknown;
  /** Called after each placement, for example to scroll the active item into view. */
  placed?: (container: HTMLElement, target: HTMLElement) => void;
};

/**
 * Keeps a sliding glass "pill" under the active item of a group (sidebar links, tabs,
 * segmented controls). It follows the tracked signals after each render, size changes of the
 * container or the active item, and web-font loading. Only transform, width and height
 * change, and the first placement jumps into place instead of sliding in from the corner.
 * Call from a component's injection context.
 */
export function slidingIndicator(opts: IndicatorOptions): void {
  let observer: ResizeObserver | null = null;
  let observedContainer: HTMLElement | null = null;
  let observedTarget: HTMLElement | null = null;

  const place = (): void => {
    const container = opts.container();
    const pill = opts.indicator();
    if (!container || !pill) return;
    const target = opts.active(container);
    if (!target || target.offsetParent === null) {
      pill.removeAttribute('data-on');
      return;
    }
    pill.style.transform = `translate3d(${target.offsetLeft}px, ${target.offsetTop}px, 0)`;
    pill.style.width = `${target.offsetWidth}px`;
    pill.style.height = `${target.offsetHeight}px`;
    if (!pill.hasAttribute('data-on')) {
      pill.setAttribute('data-on', '');
      // Slide only from the second placement on.
      requestAnimationFrame(() => pill.setAttribute('data-animate', ''));
    }
    if (observer) {
      if (observedContainer !== container) {
        if (observedContainer) observer.unobserve(observedContainer);
        observer.observe(container);
        observedContainer = container;
      }
      if (observedTarget !== target) {
        if (observedTarget) observer.unobserve(observedTarget);
        observer.observe(target);
        observedTarget = target;
      }
    }
    opts.placed?.(container, target);
  };

  afterRenderEffect(() => {
    opts.track();
    place();
  });

  afterNextRender(() => {
    if (typeof ResizeObserver !== 'undefined') {
      observer = new ResizeObserver(() => place());
      place();
    }
    document.fonts?.ready.then(() => place()).catch(() => undefined);
  });

  inject(DestroyRef).onDestroy(() => observer?.disconnect());
}
