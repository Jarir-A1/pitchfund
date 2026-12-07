import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { LucidePlay, LucidePlus, LucideCircleStop } from '@lucide/angular';
import { num } from '../../core/format';
import { injectJudgingMutation, type EvaluationSummary, type StudyStarted, type StudyStopped } from '../../core/queries/judging';
import { ToastService } from '../../core/toast';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { Meter } from '../../ui/data';
import { ConfirmService } from '../../ui/dialog';
import { Notice } from '../../ui/feedback';

type PresetKey = 'quick' | 'standard';

/** Rounds a token count for display: 112,000 -> "112k". */
const kTokens = (n: number): string => (n >= 1000 ? `${num(Math.round(n / 1000))}k` : num(n));

/**
 * The evaluation's single control: choose Quick or Standard, see what it will cost before
 * starting (AI calls, time with a safety margin, tokens against the daily allowance), then
 * follow its progress, stop it, or add runs to the latest study later.
 */
@Component({
  selector: 'pf-evaluation-run-panel',
  imports: [Badge, Button, Card, CardBody, CardHeader, Meter, Notice, LucidePlay, LucidePlus, LucideCircleStop],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header
        title="Run the evaluation"
        description="One run measures consistency, order bias and length bias together. The other tabs use the official run and need no extra AI calls."
      />
      <pf-card-body class="space-y-4">
        @if (active(); as a) {
          <div class="space-y-2" aria-live="polite">
            <div class="flex flex-wrap items-center gap-2 text-[13.5px]">
              <span class="font-medium">{{ presetLabel(a.preset) }} evaluation in progress</span>
              <pf-badge [tone]="a.waiting_for_model ? 'warning' : 'ai'" [live]="!a.waiting_for_model">
                {{ a.waiting_for_model ? 'Waiting for the AI provider' : 'Running' }}
              </pf-badge>
            </div>
            <pf-meter [value]="a.tasks_done" [max]="a.tasks_total > 0 ? a.tasks_total : 1" tone="ai" label="Evaluation progress">
              <span value>{{ num(a.tasks_done) }} of {{ num(a.tasks_total) }} scoring tasks · {{ a.runs_done }} of {{ a.runs_total }} runs finished</span>
              <span value>{{ a.minutes_left > 0 ? 'About ' + a.minutes_left + ' min left' : 'Finishing' }}</span>
            </pf-meter>
            @if (a.waiting_for_model) {
              <p class="text-[12.5px] text-fg-muted">
                The AI provider has paused requests, usually because a rate limit was reached. The runs continue by themselves when it accepts requests again.
              </p>
            }
            <p class="text-[12.5px] text-fg-subtle">The runs continue in the background, so you can leave this page. Stopping keeps every run that has finished.</p>
            <button pfButton variant="secondary" [loading]="stop.isPending()" (click)="confirmStop()"><svg lucideCircleStop></svg>Stop the evaluation</button>
          </div>
        } @else if (plan(); as p) {
          <div class="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Evaluation preset">
            @for (o of p.presets; track o.key) {
              <button
                type="button"
                role="radio"
                [attr.aria-checked]="choice() === o.key"
                (click)="choice.set(o.key)"
                [class]="optionClass(o.key)"
              >
                <span class="flex items-center gap-2">
                  <span class="text-[14px] font-semibold">{{ o.label }}</span>
                  @if (o.key === 'standard') {
                    <pf-badge tone="primary">Recommended for the report</pf-badge>
                  }
                </span>
                <span class="mt-1 block text-[12.5px] leading-snug text-fg-muted">{{ o.description }}</span>
                <span class="mt-2 block text-[13px]">
                  About <strong class="num">{{ o.minutes_low }}–{{ o.minutes_high }} minutes</strong>
                </span>
                <span class="mt-0.5 block text-[12px] text-fg-subtle">
                  {{ o.new_runs }} judging {{ o.new_runs === 1 ? 'run' : 'runs' }} · {{ num(o.ai_calls) }} AI calls · about {{ kTokens(o.tokens) }} tokens
                </span>
              </button>
            }
          </div>

          <p class="text-[12.5px] leading-relaxed text-fg-muted">
            {{ p.proposals }} {{ p.proposals === 1 ? 'proposal' : 'proposals' }} × {{ p.criteria }} criteria.
            @if (p.official_run_reused) {
              The official run already counts as the first judgement of every proposal.
            } @else {
              The official run cannot be reused (none yet, or it used a different model, rubric or set of proposals), so every judgement is a new run.
            }
            @if (p.length_team) {
              The length study uses the proposal of {{ p.length_team }}, the one of median length.
            }
            Times include a safety margin of 5 to 10 minutes and are
            {{ p.speed_measured ? 'based on the speed of your recent judging runs (about ' + num(p.seconds_per_call) + ' s per AI call).' : 'based on a typical free AI plan (about 1 minute per AI call).' }}
          </p>

          @if (selected(); as o) {
            @if (o.over_budget && p.daily_token_budget) {
              <pf-notice tone="warning" title="This may exceed the AI provider's daily allowance">
                The provider allows about {{ kTokens(p.daily_token_budget) }} tokens a day, and your judging runs used about {{ kTokens(p.tokens_used_24h) }} in the last 24 hours.
                The evaluation still finishes, but it waits for the allowance to reset, which can take several hours. Quick needs fewer tokens.
              </pf-notice>
            }
          }

          @if (summary().start_problem; as problem) {
            <pf-notice tone="neutral">{{ problem }}</pf-notice>
          }
          <div class="flex flex-wrap items-center gap-2">
            <button pfButton [loading]="start.isPending()" [disabled]="!summary().can_start_studies" (click)="run()">
              <svg lucidePlay></svg>Run {{ selected()?.label ?? '' }} evaluation
            </button>
            @if (hasStudy()) {
              <button pfButton variant="secondary" [loading]="more.isPending()" [disabled]="!summary().can_add_runs" (click)="addRun()" [attr.title]="summary().add_runs_problem">
                <svg lucidePlus></svg>Add one more run
              </button>
            }
          </div>
          @if (hasStudy() && summary().add_runs_problem && summary().can_start_studies) {
            <p class="text-[12.5px] text-fg-subtle">{{ summary().add_runs_problem }}</p>
          } @else if (hasStudy()) {
            <p class="text-[12.5px] text-fg-subtle">
              Adding a run judges every proposal once more and adds it to the latest consistency and order results, for example after the daily AI allowance has reset.
            </p>
          }
        } @else {
          <p class="text-[13.5px] text-fg-muted">{{ summary().start_problem ?? 'The evaluation cannot be run in this campaign state.' }} Earlier results stay available below.</p>
        }
      </pf-card-body>
    </pf-card>
  `,
})
export class EvaluationRunPanel {
  readonly cid = input.required<string>();
  readonly summary = input.required<EvaluationSummary>();
  private readonly confirm = inject(ConfirmService);
  private readonly toast = inject(ToastService);
  protected readonly num = num;
  protected readonly kTokens = kTokens;
  protected readonly choice = signal<PresetKey>('standard');
  protected readonly plan = computed(() => this.summary().plan ?? null);
  protected readonly active = computed(() => this.summary().active ?? null);
  protected readonly selected = computed(() => this.plan()?.presets.find((p) => p.key === this.choice()) ?? null);
  protected readonly hasStudy = computed(() => this.summary().consistency.length > 0);

  protected readonly start = injectJudgingMutation(this.cid, (api, preset: PresetKey) =>
    api.post<StudyStarted>(`/campaigns/${this.cid()}/evaluation/runs`, { preset }),
  );
  protected readonly stop = injectJudgingMutation(this.cid, (api) => api.post<StudyStopped>(`/campaigns/${this.cid()}/evaluation/stop`), {
    success: (r) =>
      r.cancelled === 0
        ? 'The evaluation had already finished, so nothing was stopped.'
        : `Evaluation stopped. ${r.kept} finished ${r.kept === 1 ? 'run stays' : 'runs stay'} in the results.`,
  });
  protected readonly more = injectJudgingMutation(this.cid, (api) => api.post<StudyStarted>(`/campaigns/${this.cid()}/evaluation/more-runs`, { runs: 1 }), {
    success: 'One more run was added. It runs in the background.',
  });

  protected presetLabel(key: string | null | undefined): string {
    return key === 'quick' ? 'Quick' : key === 'standard' ? 'Standard' : 'The';
  }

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
      onSuccess: (res: StudyStarted) => {
        this.toast.success(`${preset.label} evaluation started. Expect about ${preset.minutes_low}–${preset.minutes_high} minutes; you can leave this page.`);
        if (res.note) this.toast.message(res.note);
      },
    });
  }

  protected addRun(): void {
    this.more.mutate(undefined);
  }

  protected async confirmStop(): Promise<void> {
    const { confirmed } = await this.confirm.ask({
      title: 'Stop the evaluation?',
      message: 'Unfinished runs are cancelled. Runs that have finished stay, and the results are calculated from them.',
      points: ['A run that is half done is not counted.', 'You can add runs to the study later.'],
      confirmLabel: 'Stop the evaluation',
      tone: 'danger',
    });
    if (confirmed) this.stop.mutate(undefined);
  }
}
