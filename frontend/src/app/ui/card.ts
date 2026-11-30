import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { cn } from '../core/utils';

@Component({
  selector: 'pf-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  // Content stays solid (nearly opaque, no blur): see .pf-card in styles.css.
  host: { class: 'pf-card block' },
  template: `<ng-content />`,
})
export class Card {}

/**
 * Card title row. Optional slots: an element marked `icon` (usually <pf-icon-tile>),
 * `actions` (buttons on the right) and `description` (rich text under the title).
 */
@Component({
  selector: 'pf-card-header',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex items-start gap-3 border-b border-line px-4 py-3.5 sm:px-5' },
  template: `
    <div class="mt-0.5 shrink-0 empty:hidden"><ng-content select="[icon]" /></div>
    <div class="min-w-0 flex-1">
      @if (level() === 'h3') {
        <h3 class="text-[15px] font-semibold leading-tight">{{ title() }}<ng-content select="[titleExtra]" /></h3>
      } @else {
        <h2 class="text-[15px] font-semibold leading-tight">{{ title() }}<ng-content select="[titleExtra]" /></h2>
      }
      @if (description()) {
        <p class="mt-0.5 text-[13px] text-fg-muted">{{ description() }}</p>
      }
      <div class="mt-0.5 text-[13px] text-fg-muted empty:hidden"><ng-content select="[description]" /></div>
    </div>
    <div class="flex shrink-0 items-center gap-2 empty:hidden"><ng-content select="[actions]" /></div>
  `,
})
export class CardHeader {
  readonly title = input<string>('');
  readonly description = input<string | null | undefined>();
  readonly level = input<'h2' | 'h3'>('h2');
}

@Component({
  selector: 'pf-card-body',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block px-4 py-4 sm:px-5' },
  template: `<ng-content />`,
})
export class CardBody {}

@Component({
  selector: 'pf-card-footer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex flex-wrap items-center gap-3 border-t border-line bg-surface-2/70 px-4 py-3 sm:px-5 rounded-b-[calc(var(--r-card)-1px)]' },
  template: `<ng-content />`,
})
export class CardFooter {}

export type IconTileTone = 'neutral' | 'primary' | 'ai' | 'funding' | 'award' | 'warning' | 'danger';
const TILE_TONES: Record<IconTileTone, string> = {
  neutral: 'bg-surface-3 text-fg-muted',
  primary: 'bg-primary-soft text-link',
  ai: 'bg-ai-soft text-ai',
  funding: 'bg-funding-soft text-funding',
  award: 'bg-award-soft text-award',
  warning: 'bg-warning-soft text-warning',
  danger: 'bg-danger-soft text-danger',
};

/** Small square icon tile used in card headers ("AI Judge", "Wallet", ...). */
@Component({
  selector: 'pf-icon-tile',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class]': 'classes()' },
  template: `<ng-content />`,
})
export class IconTile {
  readonly tone = input<IconTileTone>('neutral');
  protected readonly classes = computed(() =>
    cn('inline-flex size-8 items-center justify-center rounded-[10px] shadow-[inset_0_1px_0_rgba(255,255,255,0.35)] [&_svg]:size-4', TILE_TONES[this.tone()]),
  );
}
