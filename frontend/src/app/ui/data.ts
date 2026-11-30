import { ChangeDetectionStrategy, Component, Directive, ElementRef, booleanAttribute, computed, effect, input, untracked, viewChild } from '@angular/core';
import { clamp, cn } from '../core/utils';
import { CountUp } from './count-up';

const STAT_TONES = {
  default: 'text-fg',
  primary: 'text-link',
  funding: 'text-funding',
  award: 'text-award',
  ai: 'text-ai',
  danger: 'text-danger',
};
const STAT_SIZES = { sm: 'text-[17px]', md: 'text-[22px]', lg: 'text-[28px]' };

/**
 * A labelled number. Change `flashKey` to replay the live-update highlight.
 * `amount` shows virtual dollars that count up to each new value (pfCountUp, money()).
 * Put rich content in the `value` slot instead of the `value` input when needed.
 */
@Component({
  selector: 'pf-stat',
  imports: [CountUp],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block min-w-0' },
  template: `
    <div class="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">{{ label() }}</div>
    <!-- Kept on one line: no white space between the number and the value slot. -->
    <div #valueEl [class]="valueClass()">@if (amount() !== undefined) {<span [pfCountUp]="amount()"></span>} @else {<ng-container>{{ value() }}</ng-container>}<ng-content select="[value]" /></div>
    @if (hint()) {
      <div class="mt-1.5 text-[12.5px] text-fg-muted">{{ hint() }}</div>
    }
    <div class="mt-1.5 text-[12.5px] text-fg-muted empty:hidden"><ng-content select="[hint]" /></div>
  `,
})
export class Stat {
  readonly label = input.required<string>();
  readonly value = input<string | number | null | undefined>();
  /** Virtual dollars, animated from the previous amount. Leave undefined to use `value`. */
  readonly amount = input<number | null | undefined>(undefined);
  readonly hint = input<string | null | undefined>();
  readonly tone = input<keyof typeof STAT_TONES>('default');
  readonly size = input<keyof typeof STAT_SIZES>('md');
  readonly flashKey = input<string | number | null | undefined>();
  private readonly valueEl = viewChild<ElementRef<HTMLElement>>('valueEl');
  protected readonly valueClass = computed(() =>
    cn(
      'num mt-1 font-semibold leading-none tracking-tight',
      STAT_SIZES[this.size()],
      STAT_TONES[this.tone()],
      this.flashKey() !== undefined && 'flash',
    ),
  );
  private first = true;

  constructor() {
    // Replays the CSS flash on the same element, so a counting number is never re-created.
    effect(() => {
      this.flashKey();
      untracked(() => {
        if (this.first) {
          this.first = false;
          return;
        }
        const el = this.valueEl()?.nativeElement;
        if (!el) return;
        el.classList.remove('flash');
        void el.offsetWidth;
        el.classList.add('flash');
      });
    });
  }
}

/** A row of stats separated by hairlines (denser and calmer than boxed tiles). */
@Component({
  selector: 'pf-stat-row',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class:
      'grid grid-cols-2 gap-x-6 gap-y-5 sm:flex sm:flex-wrap sm:gap-0 sm:divide-x sm:divide-line [&>*]:sm:px-6 [&>*:first-child]:sm:pl-0',
  },
  template: `<ng-content />`,
})
export class StatRow {}

const METER_FILLS = {
  primary: 'bg-primary',
  funding: 'bg-funding',
  award: 'bg-award',
  ai: 'bg-ai',
  warning: 'bg-warning',
  danger: 'bg-danger',
  neutral: 'bg-fg-subtle',
};
export type MeterTone = keyof typeof METER_FILLS;

/** A progress bar. Text under it goes in the `value` slot (spread left/right). */
@Component({
  selector: 'pf-meter',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block w-full' },
  template: `
    <div
      [class]="trackClass()"
      role="progressbar"
      [attr.aria-label]="label()"
      aria-valuemin="0"
      [attr.aria-valuemax]="max()"
      [attr.aria-valuenow]="value()"
    >
      <div [class]="fillClass()" [style.width.%]="pct()"></div>
    </div>
    <div class="mt-1.5 flex justify-between text-[12px] text-fg-muted empty:hidden"><ng-content select="[value]" /></div>
  `,
})
export class Meter {
  readonly value = input.required<number>();
  readonly max = input.required<number>();
  readonly tone = input<MeterTone>('primary');
  readonly size = input<'sm' | 'md' | 'lg'>('md');
  readonly label = input<string | undefined>();
  protected readonly pct = computed(() => (this.max() > 0 ? clamp((this.value() / this.max()) * 100, 0, 100) : 0));
  protected readonly trackClass = computed(() =>
    cn('w-full overflow-hidden rounded-full bg-surface-3 shadow-[inset_0_1px_1px_rgba(15,23,42,0.06)]', { sm: 'h-1.5', md: 'h-2', lg: 'h-2.5' }[this.size()]),
  );
  protected readonly fillClass = computed(() =>
    cn('h-full rounded-full transition-[width] duration-500 ease-out', METER_FILLS[this.tone()]),
  );
}

/** Ten-segment meter: filled = already invested, highlighted = the amount being added. */
@Component({
  selector: 'pf-cap-meter',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex gap-1', 'aria-hidden': 'true' },
  template: `
    @for (cls of segments(); track $index) {
      <span [class]="cls"></span>
    }
  `,
})
export class CapMeter {
  readonly current = input.required<number>();
  readonly adding = input(0);
  readonly cap = input.required<number>();
  readonly count = input(10);
  protected readonly segments = computed(() => {
    const per = this.cap() / this.count();
    const on = Math.round(this.current() / per);
    const extra = Math.max(0, Math.round((this.current() + this.adding()) / per) - on);
    return Array.from({ length: this.count() }, (_, i) =>
      cn('h-2 flex-1 rounded-full transition-colors duration-150', i < on ? 'bg-primary' : i < on + extra ? 'bg-funding' : 'bg-surface-3'),
    );
  });
}

/** A two-column list of labels and values. Values are plain text; use <dl> directly for rich values. */
@Component({
  selector: 'pf-key-value',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <dl [class]="dense() ? 'grid grid-cols-[minmax(120px,40%)_1fr] gap-y-2 text-[13.5px]' : 'grid grid-cols-[minmax(120px,40%)_1fr] gap-y-3 text-[13.5px]'">
      @for (item of items(); track $index) {
        <dt class="pr-4 text-fg-muted">{{ item.label }}</dt>
        <dd class="min-w-0 text-fg">{{ item.value }}</dd>
      }
    </dl>
  `,
})
export class KeyValue {
  readonly items = input.required<{ label: string; value: string | number | null | undefined }[]>();
  readonly dense = input(false, { transform: booleanAttribute });
}

/**
 * Key/value list with rich values:
 *   <dl pfKv dense><div pfKvItem label="Model"><code>…</code></div></dl>
 */
@Directive({
  selector: 'dl[pfKv]',
  host: { '[class]': "dense() ? 'grid grid-cols-[minmax(120px,40%)_1fr] gap-y-2 text-[13.5px]' : 'grid grid-cols-[minmax(120px,40%)_1fr] gap-y-3 text-[13.5px]'" },
})
export class Kv {
  readonly dense = input(false, { transform: booleanAttribute });
}

@Component({
  selector: 'div[pfKvItem]',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `<dt class="pr-4 text-fg-muted">{{ label() }}</dt><dd class="min-w-0 text-fg"><ng-content /></dd>`,
})
export class KvItem {
  readonly label = input.required<string>();
}

/* ----------------------------------------------------------------------------- Table */
@Directive({ selector: '[pfTableWrap]', host: { class: 'block w-full overflow-x-auto' } })
export class TableWrap {}

@Directive({ selector: 'table[pfTable]', host: { class: 'w-full border-collapse text-[13.5px]' } })
export class Table {}

@Directive({
  selector: 'th[pfTh]',
  host: {
    class:
      'sticky top-0 z-[1] whitespace-nowrap border-b border-line bg-surface-2 px-3 py-2 text-left text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle first:pl-4 last:pr-4 sm:first:pl-5 sm:last:pr-5',
    '[class.text-right]': 'numeric()',
  },
})
export class Th {
  readonly numeric = input(false, { transform: booleanAttribute });
}

@Directive({
  selector: 'td[pfTd]',
  host: {
    class: 'border-b border-line px-3 py-2.5 align-middle first:pl-4 last:pr-4 sm:first:pl-5 sm:last:pr-5',
    '[class.num]': 'numeric()',
    '[class.text-right]': 'numeric()',
  },
})
export class Td {
  readonly numeric = input(false, { transform: booleanAttribute });
}

@Directive({
  selector: 'tr[pfTr]',
  host: {
    '[class]': 'classes()',
  },
})
export class Tr {
  readonly interactive = input(false, { transform: booleanAttribute });
  readonly selected = input(false, { transform: booleanAttribute });
  protected readonly classes = computed(() =>
    cn('last:[&>td]:border-b-0', this.interactive() && 'cursor-pointer hover:bg-surface-2', this.selected() && 'bg-primary-soft/60'),
  );
}

export const TABLE = [TableWrap, Table, Th, Td, Tr] as const;
export const KV = [Kv, KvItem] as const;
