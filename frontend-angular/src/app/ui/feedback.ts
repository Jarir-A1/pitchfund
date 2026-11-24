import { ChangeDetectionStrategy, Component, booleanAttribute, computed, input } from '@angular/core';
import { LucideCircleAlert, LucideCircleCheck, LucideDynamicIcon, LucideInfo, LucideTriangleAlert, type LucideIcon } from '@lucide/angular';
import { cn } from '../core/utils';

@Component({
  selector: 'pf-spinner',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'inline-flex' },
  template: `
    <svg [class]="cls()" [attr.width]="size()" [attr.height]="size()" viewBox="0 0 24 24" fill="none" role="status" aria-label="Loading">
      <circle cx="12" cy="12" r="9" stroke="currentColor" stroke-opacity="0.2" stroke-width="3" />
      <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" stroke-width="3" stroke-linecap="round" />
    </svg>
  `,
})
export class Spinner {
  readonly size = input(16);
  readonly extra = input('', { alias: 'svgClass' });
  protected readonly cls = computed(() => cn('animate-spin text-current', this.extra()));
}

@Component({
  selector: 'pf-skeleton',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block animate-pulse rounded-[var(--r)] bg-surface-3', 'aria-hidden': 'true' },
  template: '',
})
export class Skeleton {}

export type NoticeTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger' | 'primary' | 'ai' | 'funding' | 'award';

const NOTICE_TONES: Record<NoticeTone, { box: string; icon: string; Icon: LucideIcon }> = {
  neutral: { box: 'bg-surface-2 border-line', icon: 'text-fg-muted', Icon: LucideInfo },
  info: { box: 'bg-info-soft border-info-line', icon: 'text-info', Icon: LucideInfo },
  primary: { box: 'bg-primary-soft border-primary-line', icon: 'text-link', Icon: LucideInfo },
  success: { box: 'bg-success-soft border-success-line', icon: 'text-success', Icon: LucideCircleCheck },
  funding: { box: 'bg-funding-soft border-funding-line', icon: 'text-funding', Icon: LucideCircleCheck },
  warning: { box: 'bg-warning-soft border-warning-line', icon: 'text-warning', Icon: LucideTriangleAlert },
  danger: { box: 'bg-danger-soft border-danger-line', icon: 'text-danger', Icon: LucideCircleAlert },
  ai: { box: 'bg-ai-soft border-ai-line', icon: 'text-ai', Icon: LucideInfo },
  award: { box: 'bg-award-soft border-award-line', icon: 'text-award', Icon: LucideInfo },
};

/**
 * An inline message. Use `title` for the key sentence and the content for detail.
 * Put a button in an element marked `action` to show it on the right.
 */
@Component({
  selector: 'pf-notice',
  imports: [LucideDynamicIcon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    '[class]': 'boxClass()',
    '[attr.role]': "tone() === 'danger' || tone() === 'warning' ? 'alert' : null",
  },
  template: `
    <svg [lucideIcon]="iconData()" [class]="iconClass()" aria-hidden="true"></svg>
    <div class="min-w-0 flex-1">
      @if (title()) {
        <div class="font-semibold text-fg">{{ title() }}</div>
      }
      <div class="text-fg-muted empty:hidden" [class.mt-0.5]="!!title()"><ng-content /></div>
    </div>
    <div class="shrink-0 self-center empty:hidden"><ng-content select="[action]" /></div>
  `,
})
export class Notice {
  readonly tone = input<NoticeTone>('neutral');
  readonly title = input<string | null | undefined>();
  readonly icon = input<LucideIcon | null>(null);
  protected readonly iconData = computed(() => this.icon() ?? NOTICE_TONES[this.tone()].Icon);
  protected readonly boxClass = computed(() =>
    cn('flex gap-3 rounded-[var(--r-lg)] border px-3.5 py-3 text-[13.5px] leading-snug', NOTICE_TONES[this.tone()].box),
  );
  protected readonly iconClass = computed(() => cn('mt-[1px] size-4 shrink-0', NOTICE_TONES[this.tone()].icon));
}

/** A centred placeholder for empty lists. Put buttons in an element marked `action`. */
@Component({
  selector: 'pf-empty-state',
  imports: [LucideDynamicIcon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class]': "compact() ? 'flex flex-col items-center text-center px-4 py-8' : 'flex flex-col items-center text-center px-6 py-14'" },
  template: `
    @if (icon(); as ic) {
      <div class="mb-3 flex size-10 items-center justify-center rounded-full border border-line bg-surface-2 text-fg-subtle">
        <svg [lucideIcon]="ic" class="size-5" aria-hidden="true"></svg>
      </div>
    }
    <h3 class="text-[15px] font-semibold">{{ title() }}</h3>
    <p class="mt-1 max-w-[52ch] text-[13.5px] text-fg-muted empty:hidden"><ng-content /></p>
    <div class="mt-4 flex flex-wrap justify-center gap-2 empty:hidden"><ng-content select="[action]" /></div>
  `,
})
export class EmptyState {
  readonly icon = input<LucideIcon | null>(null);
  readonly title = input.required<string>();
  readonly compact = input(false, { transform: booleanAttribute });
}

export type ProgressLine = { text: string; state: 'done' | 'active' | 'pending' | 'error' };

/** Live progress lines for long AI operations (judging, coaching). */
@Component({
  selector: 'pf-progress-lines',
  imports: [Spinner, LucideCircleCheck, LucideCircleAlert],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ol class="space-y-1.5 font-mono text-[12.5px]" aria-live="polite">
      @for (line of lines(); track $index) {
        <li
          class="flex items-start gap-2"
          [class.text-fg-muted]="line.state === 'done'"
          [class.text-fg-subtle]="line.state === 'pending'"
          [class.text-danger]="line.state === 'error'"
          [class.text-fg]="line.state === 'active'"
        >
          <span class="mt-[3px] inline-flex size-3 items-center justify-center">
            @if (line.state === 'active' && active()) {
              <pf-spinner [size]="11" />
            } @else if (line.state === 'done') {
              <svg lucideCircleCheck class="size-3 text-success" aria-hidden="true"></svg>
            } @else if (line.state === 'error') {
              <svg lucideCircleAlert class="size-3" aria-hidden="true"></svg>
            } @else {
              <span class="size-1.5 rounded-full bg-current opacity-50"></span>
            }
          </span>
          <span class="min-w-0 flex-1 break-words">{{ line.text }}</span>
        </li>
      }
    </ol>
  `,
})
export class ProgressLines {
  readonly lines = input.required<ProgressLine[]>();
  readonly active = input(false, { transform: booleanAttribute });
}
