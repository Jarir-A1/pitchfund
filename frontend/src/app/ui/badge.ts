import { ChangeDetectionStrategy, Component, booleanAttribute, computed, input } from '@angular/core';
import { cn } from '../core/utils';

export type BadgeTone =
  | 'neutral'
  | 'primary'
  | 'funding'
  | 'award'
  | 'ai'
  | 'danger'
  | 'warning'
  | 'info'
  | 'success'
  | 'silver'
  | 'bronze'
  | 'outline';

const TONES: Record<BadgeTone, string> = {
  neutral: 'bg-surface-3 text-fg-muted border-line',
  primary: 'bg-primary-soft text-link border-primary-line',
  funding: 'bg-funding-soft text-funding border-funding-line',
  award: 'bg-award-soft text-award border-award-line',
  ai: 'bg-ai-soft text-ai border-ai-line',
  danger: 'bg-danger-soft text-danger border-danger-line',
  warning: 'bg-warning-soft text-warning border-warning-line',
  info: 'bg-info-soft text-info border-info-line',
  success: 'bg-success-soft text-success border-success-line',
  silver: 'bg-silver-soft text-silver border-line',
  bronze: 'bg-bronze-soft text-bronze border-line',
  outline: 'bg-transparent text-fg-muted border-line-strong',
};

@Component({
  selector: 'pf-badge',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class]': 'classes()' },
  template: `
    @if (live()) {
      <span class="live-dot" aria-hidden="true"></span>
    } @else if (dot()) {
      <span class="size-1.5 rounded-full bg-current" aria-hidden="true"></span>
    }
    <ng-content />
  `,
})
export class Badge {
  readonly tone = input<BadgeTone>('neutral');
  readonly dot = input(false, { transform: booleanAttribute });
  readonly live = input(false, { transform: booleanAttribute });
  protected readonly classes = computed(() =>
    cn(
      'inline-flex h-[22px] items-center gap-1.5 whitespace-nowrap rounded-[var(--r-sm)] border px-1.5 text-[12px] font-medium leading-none [&_svg]:size-3',
      TONES[this.tone()],
    ),
  );
}

/** Campaign lifecycle states (IR Figure 3) with consistent colours everywhere. */
export const STATUS_META: Record<string, { label: string; tone: BadgeTone; hint: string }> = {
  draft: { label: 'Draft', tone: 'neutral', hint: 'The lecturer is setting up the campaign.' },
  open: { label: 'Open', tone: 'info', hint: 'Teams upload and revise. The Pitch Coach is active.' },
  funding: { label: 'Funding', tone: 'funding', hint: 'Investment window. Funding updates live.' },
  locked: { label: 'Locked', tone: 'warning', hint: 'Submissions are frozen. The AI Judge can run.' },
  review: { label: 'In review', tone: 'ai', hint: 'The lecturer is auditing the cited evidence.' },
  published: { label: 'Published', tone: 'award', hint: 'Awards are confirmed and announced.' },
  archived: { label: 'Archived', tone: 'outline', hint: 'Read-only record of the semester.' },
};

@Component({
  selector: 'pf-status-badge',
  imports: [Badge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    <pf-badge [tone]="meta().tone" [live]="status() === 'funding'" [dot]="status() !== 'funding'" [attr.title]="meta().hint">
      {{ meta().label }}
    </pf-badge>
  `,
})
export class StatusBadge {
  readonly status = input.required<string>();
  protected readonly meta = computed(() => STATUS_META[this.status()] ?? { label: this.status(), tone: 'neutral' as BadgeTone, hint: '' });
}

@Component({
  selector: 'pf-award-badge',
  imports: [Badge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @switch (award()) {
      @case (null) {
        <span class="text-[12px] text-fg-subtle">—</span>
      }
      @case (undefined) {
        <span class="text-[12px] text-fg-subtle">—</span>
      }
      @case ('') {
        <span class="text-[12px] text-fg-subtle">—</span>
      }
      @case ('1st') {
        <pf-badge tone="award">1st place</pf-badge>
      }
      @case ('2nd') {
        <pf-badge tone="silver">2nd place</pf-badge>
      }
      @case ('3rd') {
        <pf-badge tone="bronze">3rd place</pf-badge>
      }
      @case ('funding_prize') {
        <pf-badge tone="funding">Funding prize</pf-badge>
      }
      @default {
        <pf-badge>{{ award() }}</pf-badge>
      }
    }
  `,
})
export class AwardBadge {
  readonly award = input<string | null | undefined>();
}
