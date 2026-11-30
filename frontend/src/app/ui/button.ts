import { ChangeDetectionStrategy, Component, ElementRef, booleanAttribute, computed, inject, input } from '@angular/core';
import { cn } from '../core/utils';
import { Spinner } from './feedback';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'subtle' | 'link';
export type ButtonSize = 'sm' | 'md' | 'lg';

const BASE =
  'inline-flex items-center justify-center gap-2 whitespace-nowrap font-medium select-none no-underline hover:no-underline ' +
  'transition-[background-color,border-color,color,box-shadow] duration-150 ' +
  'disabled:pointer-events-none disabled:opacity-50 aria-disabled:pointer-events-none aria-disabled:opacity-50 [&_svg]:shrink-0';

const VARIANTS: Record<ButtonVariant, string> = {
  primary:
    'bg-primary text-on-fill border border-primary hover:bg-primary-hover hover:border-primary-hover active:bg-primary-press shadow-1',
  secondary: 'bg-surface text-fg border border-line-strong hover:bg-surface-3 active:bg-sunken shadow-1',
  ghost: 'bg-transparent text-fg-muted border border-transparent hover:bg-surface-3 hover:text-fg',
  danger: 'bg-danger text-on-fill border border-danger hover:brightness-95 active:brightness-90 shadow-1',
  subtle: 'bg-primary-soft text-link border border-primary-line hover:brightness-[0.98]',
  link: 'bg-transparent text-link border-0 px-0 h-auto hover:underline underline-offset-2',
};

const SIZES: Record<ButtonSize, string> = {
  sm: 'h-8 px-2.5 text-[13px] rounded-[var(--r)] [&_svg]:size-3.5',
  md: 'h-9 px-3.5 text-[14px] rounded-[var(--r)] [&_svg]:size-4',
  lg: 'h-11 px-5 text-[15px] rounded-[var(--r-lg)] [&_svg]:size-[18px]',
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
      'inline-flex items-center justify-center rounded-[var(--r)] text-fg-muted transition-colors duration-150',
      'hover:bg-surface-3 hover:text-fg disabled:opacity-50 disabled:pointer-events-none',
      this.size() === 'sm' ? 'size-8 [&_svg]:size-4' : 'size-9 [&_svg]:size-[18px]',
      this.bordered() && 'border border-line bg-surface',
    ),
  );
}
