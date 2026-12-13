import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { LucideCircleStop, LucidePlay, LucideQuote, LucideRepeat2, LucideUserCheck } from '@lucide/angular';
import { dateTime, num } from '../../core/format';
import { injectJudgingMutation, type EvaluationSummary, type StudyStarted, type StudyStopped } from '../../core/queries/judging';
import { ToastService } from '../../core/toast';
import { Badge, type BadgeTone } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader, IconTile } from '../../ui/card';
import { Meter } from '../../ui/data';
import { ConfirmService } from '../../ui/dialog';
import { Notice } from '../../ui/feedback';

type CheckStatus = 'pass' | 'fail' | 'not_run' | 'running';
type PresetKey = 'quick' | 'standard';

const STATUS: Record<CheckStatus, { label: string; tone: BadgeTone }> = {
  pass: { label: 'Passed', tone: 'success' },
  fail: { label: 'Needs attention', tone: 'danger' },
  not_run: { label: 'Not measured yet', tone: 'neutral' },
  running: { label: 'Running', tone: 'ai' },
};

const percent = (share: number | null | undefined): string => (share === null || share === undefined ? '—' : `${num(share * 100, 0)}%`);

/** The one-line verdict at the top of the lab: how many of the three checks passed. */
@Component({
  selector: 'pf-eval-overview',
  imports: [Badge, Card],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <div class="flex flex-wrap items-center gap-x-6 gap-y-3 p-5">
        <div class="min-w-0 flex-1">
          <p class="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Can the AI Judge be trusted?</p>
          <p class="mt-1 text-[22px] font-semibold leading-tight">{{ headline() }}</p>
          <p class="mt-1 text-[13.5px] text-fg-muted">{{ subline() }}</p>
        </div>
        <ul class="flex flex-wrap gap-2" aria-label="The three checks">
          @for (c of chips(); track c.name) {
            <li><pf-badge [tone]="c.tone" dot>{{ c.name }}: {{ c.label }}</pf-badge></li>
          }
        </ul>
      </div>
    </pf-card>
  `,
})
export class EvalOverview {
  readonly summary = input.required<EvaluationSummary>();

  protected readonly chips = computed(() => {
    const s = this.summary();
    return [
      { name: 'Consistency', ...STATUS[s.consistency.status] },
      { name: 'Evidence', ...STATUS[s.evidence.status] },
      { name: 'Agreement', ...STATUS[s.agreement.status] },
    ];
  });
  protected readonly headline = computed(() => {
    const { checks_passed: passed, checks_measured: measured } = this.summary();
    if (measured === 0) return 'Not measured yet';
    return measured === 3 ? `${passed} of 3 checks passed` : `${passed} of ${measured} measured checks passed`;
  });
  protected readonly subline = computed(() => {
    const { checks_passed: passed, checks_measured: measured } = this.summary();
    if (measured === 0) return 'Run the AI Judge, then run the evaluation and mark the proposals blind. Each check below says what it needs.';
    if (measured < 3) return 'Each check below says what it still needs. The ones not measured yet do not count as failed.';
    if (passed === 3) return 'The Judge gave steady scores, backed them with real quotations, and agreed with your own marks.';
    return 'Open the check that needs attention below: it says which criteria to look at.';
  });
}

/** Choose Quick or Standard, see how long it takes, start it; then follow it or stop it. */
@Component({
  selector: 'pf-eval-run',
  imports: [Badge, Button, Card, CardBody, CardHeader, Meter, Notice, LucidePlay, LucideCircleStop],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header
        title="Run the evaluation"
        description="Judges every proposal again, to test whether the AI gives the same scores. The other two checks read the official run and need no extra AI calls."
      />
      <pf-card-body class="space-y-4">
        @if (summary().progress; as p) {
          <div class="space-y-2" aria-live="polite">
            <div class="flex flex-wrap items-center gap-2 text-[13.5px]">
              <span class="font-medium">{{ p.preset === 'standard' ? 'Standard' : 'Quick' }} evaluation in progress</span>
              <pf-badge [tone]="p.waiting_for_model ? 'warning' : 'ai'" [live]="!p.waiting_for_model">
                {{ p.waiting_for_model ? 'Waiting for the AI provider' : 'Running' }}
              </pf-badge>
            </div>
            <pf-meter [value]="p.tasks_done" [max]="p.tasks_total > 0 ? p.tasks_total : 1" tone="ai" label="Evaluation progress">
              <span value>{{ num(p.tasks_done) }} of {{ num(p.tasks_total) }} scores</span>
              <span value>{{ p.minutes_left > 0 ? 'About ' + p.minutes_left + ' min left' : 'Finishing' }}</span>
            </pf-meter>
            @if (p.waiting_for_model) {
              <p class="text-[12.5px] text-fg-muted">The AI provider is busy or has reached a limit. The evaluation continues by itself when it accepts requests again.</p>
            }
            <p class="text-[12.5px] text-fg-subtle">It runs in the background, so you can leave this page.</p>
            <button pfButton variant="secondary" [loading]="stop.isPending()" (click)="confirmStop()"><svg lucideCircleStop></svg>Stop</button>
          </div>
        } @else if (summary().presets.length > 0) {
          <div class="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="How thorough">
            @for (o of summary().presets; track o.key) {
              <button type="button" role="radio" [attr.aria-checked]="choice() === o.key" (click)="choice.set(o.key)" [class]="optionClass(o.key)">
                <span class="text-[14px] font-semibold">{{ o.label }}</span>
                <span class="mt-1 block text-[12.5px] leading-snug text-fg-muted">{{ o.description }}</span>
                <span class="mt-2 block text-[13px]">About <strong class="num">{{ o.minutes_low }}–{{ o.minutes_high }} minutes</strong></span>
              </button>
            }
          </div>
          @if (summary().run_problem; as problem) {
            <pf-notice tone="neutral">{{ problem }}</pf-notice>
          }
          <button pfButton [loading]="start.isPending()" [disabled]="!summary().can_run" (click)="run()">
            <svg lucidePlay></svg>Run the {{ selected()?.label ?? '' }} evaluation
          </button>
        } @else {
          <p class="text-[13.5px] text-fg-muted">{{ summary().run_problem ?? 'The evaluation cannot be run in this campaign state.' }} Earlier results stay below.</p>
        }
      </pf-card-body>
    </pf-card>
  `,
})
export class EvalRun {
  readonly cid = input.required<string>();
  readonly summary = input.required<EvaluationSummary>();
  private readonly confirm = inject(ConfirmService);
  private readonly toast = inject(ToastService);
  protected readonly num = num;
  protected readonly choice = signal<PresetKey>('quick');
  protected readonly selected = computed(() => this.summary().presets.find((p) => p.key === this.choice()) ?? null);

  protected readonly start = injectJudgingMutation(this.cid, (api, preset: PresetKey) =>
    api.post<StudyStarted>(`/campaigns/${this.cid()}/evaluation/runs`, { preset }),
  );
  protected readonly stop = injectJudgingMutation(this.cid, (api) => api.post<StudyStopped>(`/campaigns/${this.cid()}/evaluation/stop`), {
    success: (r) => (r.cancelled === 0 ? 'The evaluation had already finished.' : 'Evaluation stopped. Judgements that had finished still count.'),
  });

  protected optionClass(key: PresetKey): string {
    const on = this.choice() === key;
    return [
      'rounded-[var(--r-lg)] border p-3.5 text-left transition-colors duration-150 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-focus/20',
      on ? 'border-primary bg-primary-soft shadow-[0_0_0_1px_var(--primary)]' : 'border-line hover:border-line-strong hover:bg-surface-2',
    ].join(' ');
  }

  protected run(): void {
    const preset = this.selected();
    if (!preset) return;
    this.start.mutate(preset.key, {
      onSuccess: () => this.toast.success(`${preset.label} evaluation started. Expect about ${preset.minutes_low}–${preset.minutes_high} minutes.`),
    });
  }

  protected async confirmStop(): Promise<void> {
    const { confirmed } = await this.confirm.ask({
      title: 'Stop the evaluation?',
      message: 'Unfinished judgements are cancelled. Judgements that have finished still count.',
      confirmLabel: 'Stop the evaluation',
      tone: 'danger',
    });
    if (confirmed) this.stop.mutate(undefined);
  }
}

/** The frame every check card shares: the question it answers, its verdict and its pass mark. */
@Component({
  selector: 'pf-check-card',
  imports: [Badge, Card, CardBody, CardHeader, IconTile],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block h-full' },
  template: `
    <pf-card class="flex h-full flex-col">
      <pf-card-header [title]="title()" [description]="question()">
        <pf-icon-tile icon tone="ai"><ng-content select="[icon]" /></pf-icon-tile>
        <pf-badge actions [tone]="badge().tone">{{ badge().label }}</pf-badge>
      </pf-card-header>
      <pf-card-body class="flex flex-1 flex-col gap-4">
        <ng-content />
        <p class="mt-auto rounded-[var(--r)] bg-surface-2 px-3 py-2 text-[12.5px] text-fg-muted">
          <span class="font-medium text-fg">Pass mark: </span>{{ passMark() }}
        </p>
      </pf-card-body>
    </pf-card>
  `,
})
export class CheckCard {
  readonly title = input.required<string>();
  readonly question = input.required<string>();
  readonly status = input.required<CheckStatus>();
  readonly passMark = input.required<string>();
  protected readonly badge = computed(() => STATUS[this.status()]);
}

/** A big number with a plain sentence under it. */
@Component({
  selector: 'pf-headline-number',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <div class="num text-[30px] font-semibold leading-none tracking-tight">{{ value() }}</div>
    <p class="mt-1.5 text-[13px] leading-snug text-fg-muted">{{ caption() }}</p>
  `,
})
export class HeadlineNumber {
  readonly value = input.required<string>();
  readonly caption = input.required<string>();
}

@Component({
  selector: 'pf-consistency-check',
  imports: [CheckCard, HeadlineNumber, Meter, LucideRepeat2],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let c = summary().consistency;
    <pf-check-card
      title="Consistency"
      question="Does a proposal get the same score when it is judged again?"
      [status]="c.status"
      passMark="no score moves by more than one rubric band between judgements."
    >
      <svg icon lucideRepeat2></svg>
      @if (c.items > 0) {
        <pf-headline-number [value]="c.within_band + ' of ' + c.items" caption="scores stayed within one rubric band" />
        <ul class="space-y-2.5" aria-label="Per criterion">
          @for (k of c.criteria; track k.code) {
            @if (k.items > 0) {
              <li>
                <div class="mb-1 flex items-baseline justify-between gap-2 text-[12.5px]">
                  <span class="truncate"><span class="font-medium">{{ k.code }}</span> {{ k.title }}</span>
                  <span class="num shrink-0 text-fg-subtle">largest change {{ num(k.largest_change ?? 0, 1) }} of {{ num(k.band_width, 1) }} pts</span>
                </div>
                <pf-meter size="sm" [value]="k.within_band" [max]="k.items" [tone]="k.within_band === k.items ? 'success' : 'danger'" [label]="k.code + ' within one band'" />
              </li>
            }
          }
        </ul>
        <p class="text-[12px] text-fg-subtle">
          {{ c.judgements }} judgements of every proposal{{ c.preset ? ' (' + (c.preset === 'standard' ? 'Standard' : 'Quick') + ')' : '' }}{{ c.measured_at ? ', ' + dateTime(c.measured_at) : '' }}.
        </p>
      } @else {
        <pf-headline-number value="—" [caption]="c.note ?? 'Not measured yet.'" />
      }
      @if (c.items > 0 && c.note) {
        <p class="text-[12.5px] text-fg-muted">{{ c.note }}</p>
      }
    </pf-check-card>
  `,
})
export class ConsistencyCheckCard {
  readonly summary = input.required<EvaluationSummary>();
  protected readonly num = num;
  protected readonly dateTime = dateTime;
}

@Component({
  selector: 'pf-evidence-check',
  imports: [CheckCard, HeadlineNumber, Meter, LucideQuote],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let e = summary().evidence;
    <pf-check-card
      title="Evidence"
      question="Is each AI score backed by exact quotations?"
      [status]="e.status"
      passMark="at least 90% of the scores are backed by verified quotations."
    >
      <svg icon lucideQuote></svg>
      @if (e.scores > 0) {
        <pf-headline-number [value]="percent(e.verified_share)" caption="of the AI's scores are backed by word-for-word quotations" />
        <pf-meter size="sm" [value]="e.verified" [max]="e.scores" [tone]="e.status === 'pass' ? 'success' : 'danger'" label="Verified scores" />
        <dl class="grid grid-cols-3 gap-2 text-[12.5px]">
          <div><dt class="text-fg-subtle">Verified</dt><dd class="num text-[15px] font-semibold">{{ e.verified }}</dd></div>
          <div><dt class="text-fg-subtle">First try</dt><dd class="num text-[15px] font-semibold">{{ e.first_try }}</dd></div>
          <div><dt class="text-fg-subtle">Sent to you</dt><dd class="num text-[15px] font-semibold">{{ e.escalated }}</dd></div>
        </dl>
        @if (e.note) {
          <p class="text-[12.5px] text-fg-muted">{{ e.note }}</p>
        }
      } @else {
        <pf-headline-number value="—" [caption]="e.note ?? 'Not measured yet.'" />
      }
    </pf-check-card>
  `,
})
export class EvidenceCheckCard {
  readonly summary = input.required<EvaluationSummary>();
  protected readonly percent = percent;
}

@Component({
  selector: 'pf-agreement-check',
  imports: [Badge, Button, CheckCard, HeadlineNumber, LucideUserCheck],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let a = summary().agreement;
    <pf-check-card
      title="Agreement with you"
      question="Does the AI mark the way you do?"
      [status]="a.status"
      passMark="substantial agreement or better (weighted kappa of at least 0.61)."
    >
      <svg icon lucideUserCheck></svg>
      @if (a.kappa !== null && a.kappa !== undefined) {
        <pf-headline-number [value]="num(a.kappa, 2)" [caption]="capitalised(a.kappa_label) + ' agreement between your marks and the AI (weighted kappa: 1 is perfect, 0 is chance).'" />
        <dl class="grid grid-cols-3 gap-2 text-[12.5px]">
          <div title="The average difference between your mark and the AI's score, as a share of the criterion's maximum.">
            <dt class="text-fg-subtle">Average gap</dt><dd class="num text-[15px] font-semibold">{{ a.mean_difference === null ? '—' : num(a.mean_difference, 1) + '%' }}</dd>
          </div>
          <div title="Do you and the AI put the proposals in the same order? Spearman's rank correlation of their totals: 1 is the same order. Needs at least three proposals.">
            <dt class="text-fg-subtle">Same order</dt><dd class="num text-[15px] font-semibold">{{ a.ranking === null ? '—' : num(a.ranking, 2) }}</dd>
          </div>
          <div title="Scores you marked that the AI also verified.">
            <dt class="text-fg-subtle">Compared</dt><dd class="num text-[15px] font-semibold">{{ a.compared }}</dd>
          </div>
        </dl>
        @if (a.criteria.length > 0) {
          <ul class="flex flex-wrap gap-1.5" aria-label="Agreement per criterion">
            @for (k of a.criteria; track k.code) {
              <li><pf-badge [tone]="tone(k.label)" [attr.title]="k.title">{{ k.code }}: {{ k.label }}</pf-badge></li>
            }
          </ul>
        }
      } @else {
        <pf-headline-number value="—" [caption]="a.note ?? 'Not measured yet.'" />
      }
      @if (a.kappa !== null && a.note) {
        <p class="text-[12.5px] text-fg-muted">{{ a.note }}</p>
      }
      <div class="flex flex-wrap items-center gap-2">
        <button pfButton size="sm" variant="secondary" (click)="mark.emit()">{{ a.marked_items > 0 ? 'Review my blind marks' : 'Mark the proposals blind' }}</button>
        <span class="num text-[12px] text-fg-subtle">{{ a.marked_items }} of {{ a.total_items }} marked</span>
      </div>
    </pf-check-card>
  `,
})
export class AgreementCheckCard {
  readonly summary = input.required<EvaluationSummary>();
  readonly mark = output<void>();
  protected readonly num = num;

  protected capitalised(label: string): string {
    return label.charAt(0).toUpperCase() + label.slice(1);
  }

  protected tone(label: string): BadgeTone {
    return /almost|substantial/i.test(label) ? 'success' : /moderate/i.test(label) ? 'info' : 'neutral';
  }
}

export const EVALUATION_DASHBOARD = [EvalOverview, EvalRun, ConsistencyCheckCard, EvidenceCheckCard, AgreementCheckCard] as const;
