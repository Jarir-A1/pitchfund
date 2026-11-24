import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { dateTime, num } from '../../core/format';
import { injectJudgingMutation, type EvaluationSummary, type StudyStarted } from '../../core/queries/judging';
import { ToastService } from '../../core/toast';
import { Badge } from '../../ui/badge';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { Notice } from '../../ui/feedback';

export type StatValue = { value: number | null; p_value?: number | null; n?: number; note?: string | null };

export const statText = (s: StatValue | undefined | null, digits = 2): string =>
  !s || s.value === null || s.value === undefined ? '—' : num(s.value, digits);
export const pText = (p: number | null | undefined): string => (p === null || p === undefined ? '—' : p < 0.001 ? '< 0.001' : num(p, 3));

/** Pass / fail badge. Never colour alone: the words say it too. */
@Component({
  selector: 'pf-pass-badge',
  imports: [Badge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @if (pass() === null || pass() === undefined) {
      <pf-badge>Not enough data</pf-badge>
    } @else if (pass()) {
      <pf-badge tone="success">{{ passLabel() }}</pf-badge>
    } @else {
      <pf-badge tone="danger">{{ failLabel() }}</pf-badge>
    }
  `,
})
export class PassBadge {
  readonly pass = input<boolean | null | undefined>();
  readonly passLabel = input('Pass');
  readonly failLabel = input('Fail');
}

/** A study section: a card with a title, what it measures, and the failure condition spelled out. Optional `actions` slot. */
@Component({
  selector: 'pf-study-section',
  imports: [Card, CardBody, CardHeader],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header [title]="title()" [description]="description()">
        <div actions class="empty:hidden"><ng-content select="[actions]" /></div>
      </pf-card-header>
      <pf-card-body class="space-y-5">
        @if (failure()) {
          <p class="rounded-[var(--r)] bg-surface-2 px-3 py-2 text-[13px] text-fg-muted"><span class="font-medium text-fg">Fails when: </span>{{ failure() }}</p>
        }
        <ng-content />
      </pf-card-body>
    </pf-card>
  `,
})
export class StudySection {
  readonly title = input.required<string>();
  readonly description = input.required<string>();
  readonly failure = input<string | undefined>();
}

@Component({
  selector: 'pf-start-problem',
  imports: [Notice],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @if (!summary().can_start_studies && summary().start_problem) {
      <pf-notice tone="neutral">{{ summary().start_problem }}</pf-notice>
    }
  `,
})
export class StartProblem {
  readonly summary = input.required<EvaluationSummary>();
}

@Component({
  selector: 'pf-note-line',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @if (note()) {
      <p class="text-[12.5px] text-fg-subtle">{{ note() }}</p>
    }
  `,
})
export class NoteLine {
  readonly note = input<string | null | undefined>();
}

@Component({
  selector: 'pf-study-date',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'text-[12.5px] text-fg-subtle' },
  template: `Run {{ dateTime(at()) }}`,
})
export class StudyDate {
  readonly at = input.required<string>();
  protected readonly dateTime = dateTime;
}

/** Start one of the three run-based studies. Studies queue background runs (202). */
export function injectStartStudy<T>(cid: () => string, path: string, name: string) {
  const toast = inject(ToastService);
  const m = injectJudgingMutation(cid, (api, body: T) => api.post<StudyStarted>(`/campaigns/${cid()}/evaluation/${path}`, body), {
    success: `${name} started. It runs in the background, so you can leave this page.`,
  });
  return {
    mutation: m,
    start: (body: T) => m.mutate(body, { onSuccess: (res: StudyStarted) => res.note && toast.message(res.note) }),
  };
}

export const STUDY_PARTS = [PassBadge, StudySection, StartProblem, NoteLine, StudyDate] as const;
