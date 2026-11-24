import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { LucideArchive, LucideCheck } from '@lucide/angular';
import { dateShort } from '../../core/format';
import { LIFECYCLE, type CampaignDetail } from '../../core/queries/campaign';
import { cn } from '../../core/utils';

const STAMP: Record<string, keyof CampaignDetail['timeline']> = {
  draft: 'created_at',
  open: 'opened_at',
  funding: 'funding_started_at',
  locked: 'locked_at',
  review: 'review_started_at',
  published: 'published_at',
};

type StepView = { key: string; label: string; done: boolean; current: boolean; marker: boolean; stamp: string; lineOn: boolean; last: boolean };

/** Draft to Published, with the stage you are in marked and the date each stage began. */
@Component({
  selector: 'pf-lifecycle-stepper',
  imports: [LucideArchive, LucideCheck],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <ol class="grid grid-cols-6 gap-1" aria-label="Campaign stages">
      @for (s of steps(); track s.key; let i = $index) {
        <li class="min-w-0" [attr.aria-current]="s.current ? 'step' : null">
          <div class="flex items-center">
            <span [class]="dotClass(s)" aria-hidden="true">
              @if (s.marker) {
                <svg lucideArchive class="size-3.5"></svg>
              } @else if (s.done) {
                <svg lucideCheck class="size-3.5" [strokeWidth]="3"></svg>
              } @else {
                {{ i + 1 }}
              }
            </span>
            @if (!s.last) {
              <span [class]="s.lineOn ? 'ml-1 h-0.5 flex-1 rounded-full bg-primary' : 'ml-1 h-0.5 flex-1 rounded-full bg-line'" aria-hidden="true"></span>
            }
          </div>
          <div [class]="s.current ? 'mt-1.5 truncate pr-1 text-[12.5px] font-medium text-fg' : 'mt-1.5 truncate pr-1 text-[12.5px] font-medium text-fg-muted'">
            {{ s.marker ? 'Archived' : s.label }}
            <span class="sr-only">{{
              s.marker ? ' (archived before the results were published)' : s.done ? ' (done)' : s.current ? ' (current stage)' : ' (not reached yet)'
            }}</span>
          </div>
          <div class="num hidden truncate text-[11.5px] text-fg-subtle sm:block">{{ s.stamp || ' ' }}</div>
        </li>
      }
    </ol>
  `,
})
export class LifecycleStepper {
  readonly status = input.required<string>();
  readonly timeline = input.required<CampaignDetail['timeline']>();

  protected readonly steps = computed<StepView[]>(() => {
    const status = this.status();
    const timeline = this.timeline();
    const archived = status === 'archived';
    const last = LIFECYCLE.length - 1;
    const current = archived ? last : Math.max(0, LIFECYCLE.findIndex((s) => s.key === status));
    // Archived before publishing: the last step shows where the campaign ended instead of a tick.
    const archivedEarly = archived && !timeline.published_at;
    // An archived campaign ticks only the stages it really reached, going by its timeline.
    const done = LIFECYCLE.map((s, i) => (archived ? !(archivedEarly && i === last) && !!timeline[STAMP[s.key]] : i < current));
    return LIFECYCLE.map((s, i) => {
      const marker = archivedEarly && i === last;
      const isCurrent = i === current && !archived;
      const stamp = marker ? timeline.archived_at : timeline[STAMP[s.key]];
      return {
        key: s.key,
        label: s.label,
        done: done[i],
        current: isCurrent,
        marker,
        stamp: (done[i] || isCurrent || marker) && stamp ? dateShort(stamp as string) : '',
        lineOn: done[i] && (done[i + 1] || i + 1 === current),
        last: i === last,
      };
    });
  });

  protected dotClass(s: StepView): string {
    return cn(
      'flex size-6 shrink-0 items-center justify-center rounded-full border text-[11px] font-semibold',
      s.done && 'border-primary bg-primary text-on-fill',
      s.current && 'border-primary bg-surface text-link ring-4 ring-primary/15',
      s.marker && 'border-line-strong bg-surface-3 text-fg-muted',
      !s.done && !s.current && !s.marker && 'border-line-strong bg-surface text-fg-subtle',
    );
  }
}
