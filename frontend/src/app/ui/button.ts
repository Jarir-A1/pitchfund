import { ChangeDetectionStrategy, Component, ElementRef, booleanAttribute, computed, inject, input } from '@angular/core';
import { cn } from '../core/utils';
import { Spinner } from './feedback';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'subtle' | 'link';
export type ButtonSize = 'sm' | 'md' | 'lg';

const BASE =
  'pf-press inline-flex items-center justify-center gap-2 whitespace-nowrap font-medium select-none no-underline hover:no-underline ' +
  'disabled:pointer-events-none disabled:opacity-50 aria-disabled:pointer-events-none aria-disabled:opacity-50 [&_svg]:shrink-0';

/**
 * primary: tinted glass (brand gradient, specular top edge, inner shadow; styles.css .btn-primary).
 * secondary: clear glass. ghost/subtle/link: quiet. danger: the danger fill with its own text colour.
 */
const VARIANTS: Record<ButtonVariant, string> = {
  primary: 'btn-primary',
  secondary: 'btn-secondary',
  ghost: 'bg-transparent text-fg-muted border border-transparent hover:bg-[var(--glass-hover)] hover:text-fg active:bg-[var(--glass-press)]',
  danger: 'btn-danger',
  subtle: 'bg-primary-soft text-link border border-primary-line hover:border-primary/40 hover:bg-[color-mix(in_srgb,var(--primary-soft)_80%,var(--primary-line))]',
  link: 'bg-transparent text-link border-0 px-0 h-auto hover:underline underline-offset-2 active:scale-100',
};

const SIZES: Record<ButtonSize, string> = {
  sm: 'h-8 px-3 text-[13px] rounded-[10px] [&_svg]:size-3.5',
  md: 'h-9 px-4 text-[14px] rounded-[var(--r-ctl)] [&_svg]:size-4',
  lg: 'h-11 px-5 text-[15px] rounded-[14px] [&_svg]:size-[18px]',
};

/**
 * <button pfButton variant="secondary" [loading]="saving()">Save</button>
 * Works on <a routerLink pfButton> too. An icon is any <svg> placed before the text;
 * while `loading` it is replaced by a spinner and the button is disabled.
 */
@Component({
  selector: 'button[pfButton], a[pfButton]',
  imports: [Spinner],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    '[class]': 'classes()',
    '[attr.type]': 'isButton ? type() : null',
    '[attr.disabled]': 'isButton && (disabled() || loading()) ? "" : null',
    // A link has no `disabled` attribute: it is announced as disabled, taken out of the tab order
    // and its click is blocked (see onClick), so Enter on it does nothing either.
    '[attr.aria-disabled]': '!isButton && inactive() ? "true" : null',
    '[attr.tabindex]': '!isButton && inactive() ? "-1" : null',
    '[attr.aria-busy]': 'loading() || null',
    '(click)': 'onClick($event)',
  },
  template: `
    @if (loading()) {
      <pf-spinner [size]="size() === 'lg' ? 18 : 14" />
    } @else {
      <ng-content select="svg" />
    }
    <ng-content />
  `,
})
export class Button {
  protected readonly isButton = inject(ElementRef).nativeElement.tagName === 'BUTTON';
  readonly variant = input<ButtonVariant>('primary');
  readonly size = input<ButtonSize>('md');
  readonly loading = input(false, { transform: booleanAttribute });
  readonly disabled = input(false, { transform: booleanAttribute });
  readonly block = input(false, { transform: booleanAttribute });
  readonly type = input<'button' | 'submit' | 'reset'>('button');
  protected readonly inactive = computed(() => this.disabled() || this.loading());

  /**
   * Stops a disabled link from navigating or downloading. This listener belongs to the component,
   * so it runs before the routerLink directive's own click handler on the same element, and
   * stopImmediatePropagation keeps that handler from firing.
   */
  protected onClick(event: Event): void {
    if (this.isButton || !this.inactive()) return;
    event.preventDefault();
    event.stopImmediatePropagation();
  }

  protected readonly classes = computed(() =>
    cn(BASE, VARIANTS[this.variant()], this.variant() !== 'link' && SIZES[this.size()], this.block() && 'w-full'),
  );
}

/** A square button that shows only an icon. `label` becomes its accessible name and tooltip. */
@Component({
  selector: 'button[pfIconButton]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    '[class]': 'classes()',
    '[attr.type]': 'type()',
    '[attr.aria-label]': 'label()',
    '[attr.title]': 'label()',
  },
  template: `<ng-content />`,
})
export class IconButton {
  readonly label = input.required<string>();
  readonly size = input<'sm' | 'md'>('md');
  readonly bordered = input(false, { transform: booleanAttribute });
  readonly type = input<'button' | 'submit'>('button');
  protected readonly classes = computed(() =>
    cn(
      'pf-press inline-flex items-center justify-center rounded-[10px] text-fg-muted',
      'hover:bg-[var(--glass-hover)] hover:text-fg active:bg-[var(--glass-press)] disabled:opacity-50 disabled:pointer-events-none',
      this.size() === 'sm' ? 'size-8 [&_svg]:size-4' : 'size-9 [&_svg]:size-[18px]',
      this.bordered() && 'btn-secondary text-fg-muted',
    ),
  );
}
