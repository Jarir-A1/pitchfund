import { CdkMenu, CdkMenuItem } from '@angular/cdk/menu';
import type { ConnectedPosition } from '@angular/cdk/overlay';
import { ChangeDetectionStrategy, Component, ElementRef, booleanAttribute, computed, inject, input, model } from '@angular/core';
import { LucideCheck } from '@lucide/angular';
import { cn } from '../core/utils';

/** Menu opens below its trigger, aligned to the trigger's right edge (Radix align="end"). */
export const MENU_ALIGN_END: ConnectedPosition[] = [
  { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 6 },
  { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -6 },
];
/** Menu opens aligned to the trigger's left edge, above it when there is no room below. */
export const MENU_ALIGN_START: ConnectedPosition[] = [
  { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -6 },
  { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 6 },
];

/**
 * The menu panel. Use inside an <ng-template> opened by [cdkMenuTriggerFor]:
 *   <button [cdkMenuTriggerFor]="m" [cdkMenuPosition]="MENU_ALIGN_END">…</button>
 *   <ng-template #m><pf-menu><button pfMenuItem (triggered)="…">…</button></pf-menu></ng-template>
 */
@Component({
  selector: 'pf-menu',
  hostDirectives: [CdkMenu],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block min-w-[220px] rounded-[var(--r-lg)] border border-line bg-surface p-1 shadow-pop outline-none' },
  template: `<ng-content />`,
})
export class Menu {}

@Component({
  selector: 'button[pfMenuItem]',
  imports: [LucideCheck],
  hostDirectives: [{ directive: CdkMenuItem, inputs: ['cdkMenuItemDisabled: disabled'], outputs: ['cdkMenuItemTriggered: triggered'] }],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { type: 'button', '[class]': 'classes()' },
  template: `
    <span [class]="danger() ? 'inline-flex w-4 justify-center text-danger' : 'inline-flex w-4 justify-center text-fg-subtle'"><ng-content select="svg" /></span>
    <span class="flex-1 truncate text-left"><ng-content /></span>
    @if (checked()) {
      <svg lucideCheck class="size-4 text-link" aria-label="current"></svg>
    }
  `,
})
export class MenuItem {
  readonly danger = input(false, { transform: booleanAttribute });
  readonly checked = input(false, { transform: booleanAttribute });
  protected readonly classes = computed(() =>
    cn(
      'flex h-8 w-full cursor-pointer select-none items-center gap-2.5 rounded-[var(--r)] px-2 text-[13.5px] outline-none',
      'hover:bg-surface-3 focus:bg-surface-3 disabled:pointer-events-none disabled:opacity-50 aria-disabled:pointer-events-none aria-disabled:opacity-50 [&_svg]:size-4',
      this.danger() ? 'text-danger' : 'text-fg',
    ),
  );
}

@Component({
  selector: 'pf-menu-label',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block px-2 pb-1 pt-2 text-[11.5px] font-medium uppercase tracking-[0.05em] text-fg-subtle' },
  template: `<ng-content />`,
})
export class MenuLabel {}

@Component({
  selector: 'pf-menu-separator',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'my-1 block h-px bg-line', role: 'separator' },
  template: '',
})
export class MenuSeparator {}

export const MENU = [CdkMenu, Menu, MenuItem, MenuLabel, MenuSeparator] as const;

/* ----------------------------------------------------------------------------- Tabs */
export type TabItem = { value: string; label: string; count?: number; disabled?: boolean };

/**
 * The tab list. The page renders the active panel itself (only the active one is created,
 * like Radix tabs), wrapped in an element with role="tabpanel" and class "pt-5".
 */
@Component({
  selector: 'pf-tabs',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <div class="-mx-1 flex gap-1 overflow-x-auto border-b border-line px-1" role="tablist" aria-label="Sections" (keydown)="onKey($event)">
      @for (item of items(); track item.value) {
        <button
          type="button"
          role="tab"
          [id]="'tab-' + item.value"
          [attr.aria-selected]="value() === item.value"
          [attr.tabindex]="value() === item.value ? 0 : -1"
          [disabled]="item.disabled"
          (click)="value.set(item.value)"
          [class]="value() === item.value ? activeClass : idleClass"
        >
          {{ item.label }}
          @if (item.count !== undefined) {
            <span class="num rounded-[3px] bg-surface-3 px-1.5 py-px text-[11.5px] text-fg-muted">{{ item.count }}</span>
          }
        </button>
      }
    </div>
  `,
})
export class Tabs {
  private readonly host = inject(ElementRef<HTMLElement>).nativeElement as HTMLElement;
  readonly items = input.required<TabItem[]>();
  readonly value = model.required<string>();
  private readonly base =
    'relative -mb-px inline-flex h-10 shrink-0 items-center gap-2 border-b-2 px-2.5 text-[13.5px] font-medium hover:text-fg disabled:opacity-40';
  protected readonly activeClass = cn(this.base, 'border-primary text-fg');
  protected readonly idleClass = cn(this.base, 'border-transparent text-fg-muted');

  /** Arrow keys move between tabs, as the WAI-ARIA tabs pattern expects. */
  protected onKey(e: KeyboardEvent): void {
    if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft' && e.key !== 'Home' && e.key !== 'End') return;
    const enabled = this.items().filter((i) => !i.disabled);
    if (!enabled.length) return;
    const index = enabled.findIndex((i) => i.value === this.value());
    let next = index;
    if (e.key === 'ArrowRight') next = (index + 1) % enabled.length;
    if (e.key === 'ArrowLeft') next = (index - 1 + enabled.length) % enabled.length;
    if (e.key === 'Home') next = 0;
    if (e.key === 'End') next = enabled.length - 1;
    e.preventDefault();
    this.value.set(enabled[next].value);
    queueMicrotask(() => (this.host.querySelector(`#tab-${CSS.escape(enabled[next].value)}`) as HTMLElement | null)?.focus());
  }
}
