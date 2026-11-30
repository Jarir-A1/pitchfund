import { DestroyRef, Directive, ElementRef, effect, inject, input, untracked } from '@angular/core';
import { money } from '../core/format';

const DURATION = 700;
const REDUCED_MOTION = '(prefers-reduced-motion: reduce)';

/**
 * Shows a number and, when it changes, counts from the previous value to the new one
 * (for funding totals and wallets that update live). The first value is shown at once, the
 * final text is always exactly `format(value)` (money() by default), and with reduced motion
 * the new value simply replaces the old one.
 *
 *   <span [pfCountUp]="wallet.balance"></span>
 *   <span [pfCountUp]="count" [countUpFormat]="num"></span>
 */
@Directive({ selector: '[pfCountUp]' })
export class CountUp {
  readonly pfCountUp = input.required<number | null | undefined>();
  readonly countUpFormat = input<(value: number | null | undefined) => string>((v) => money(v));

  private readonly el = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private shown: number | null = null;
  private frame = 0;

  constructor() {
    effect(() => {
      const target = this.pfCountUp();
      const format = this.countUpFormat();
      untracked(() => this.update(target, format));
    });
    inject(DestroyRef).onDestroy(() => cancelAnimationFrame(this.frame));
  }

  private update(target: number | null | undefined, format: (value: number | null | undefined) => string): void {
    cancelAnimationFrame(this.frame);
    const from = this.shown;
    const valid = typeof target === 'number' && Number.isFinite(target);
    const reduce = typeof matchMedia === 'function' && matchMedia(REDUCED_MOTION).matches;
    if (!valid || from === null || from === target || reduce || typeof requestAnimationFrame !== 'function') {
      this.el.textContent = format(target);
      this.shown = valid ? target : null;
      return;
    }
    const start = performance.now();
    const step = (now: number): void => {
      const t = Math.min(1, (now - start) / DURATION);
      const eased = 1 - Math.pow(1 - t, 3);
      if (t < 1) {
        const value = from + (target - from) * eased;
        this.shown = value;
        this.el.textContent = format(Math.round(value));
        this.frame = requestAnimationFrame(step);
      } else {
        this.shown = target;
        this.el.textContent = format(target);
      }
    };
    this.frame = requestAnimationFrame(step);
  }
}
