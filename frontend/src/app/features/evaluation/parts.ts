import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { dateTime, num } from '../../core/format';
import { Badge } from '../../ui/badge';
import { Card, CardBody, CardHeader } from '../../ui/card';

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

export const STUDY_PARTS = [PassBadge, StudySection, NoteLine, StudyDate] as const;
