import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { LucideBan, LucidePlay, LucideRefreshCw, LucideRotateCcw, LucideScale } from '@lucide/angular';
import { dateTime, num, relative } from '../../core/format';
import { injectJudgingMutation, judgingApi, type JudgeRun, type JudgingOverview } from '../../core/queries/judging';
import { Badge, type BadgeTone } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { Meter } from '../../ui/data';
import { ConfirmService } from '../../ui/dialog';
import { Notice, ProgressLines, type ProgressLine } from '../../ui/feedback';

const RUN_TONE: Record<string, BadgeTone> = {
  queued: 'neutral',
  running: 'ai',
  waiting_for_model: 'warning',
  completed: 'success',
  failed: 'danger',
  cancelled: 'neutral',
};

/** Turns a run's counters into the progress lines shown while the Judge works. */
function progressLines(run: JudgeRun, liveMessage: string | null): ProgressLine[] {
  const waiting = run.status === 'waiting_for_model';
  const queued = run.status === 'queued';
  const scoring = run.total_tasks > 0 ? `Scoring criteria: ${run.completed_tasks} of ${run.total_tasks}` : 'Preparing the proposals';
  const lines: ProgressLine[] = [
    { text: 'Run accepted. Proposals are frozen.', state: 'done' },
    { text: queued ? 'Waiting for a worker to pick up the run' : scoring, state: waiting ? 'error' : 'active' },
  ];
  if (waiting) {
    lines.push({ text: run.status_message ?? 'The AI provider is not answering. The run is waiting and will continue by itself.', state: 'error' });
  } else if (liveMessage ?? run.status_message) {
    lines.push({ text: (liveMessage ?? run.status_message) as string, state: 'done' });
  }
  lines.push({
    text: `Quotations checked against the text: ${run.verified_count} verified, ${run.escalated_count} escalated`,
    state: run.completed_tasks > 0 ? 'active' : 'pending',
  });
  lines.push({ text: 'Calculating the proposed awards', state: 'pending' });
  return lines;
}

@Component({
  selector: 'pf-run-panel',
  imports: [Badge, Button, Card, CardBody, CardHeader, Meter, Notice, ProgressLines, LucideBan, LucidePlay, LucideRefreshCw, LucideRotateCcw, LucideScale],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let o = overview();
    <pf-card>
      <pf-card-header title="AI Judge" [description]="'Configured as: ' + o.ai_judge_label">
        <svg icon lucideScale class="size-4 text-ai"></svg>
        <ng-container actions>
          @if (active(); as run) {
            <button pfButton variant="secondary" size="sm" [loading]="cancel.isPending()" (click)="askCancel(run.id)"><svg lucideBan></svg>Cancel run</button>
          } @else {
            <button pfButton [loading]="start.isPending()" [disabled]="!canStart()" (click)="onStart()">
              @if (hasResults()) {
                <svg lucideRotateCcw></svg>
              } @else {
                <svg lucidePlay></svg>
              }
              {{ hasResults() ? 'Run again' : 'Run AI Judge' }}
            </button>
          }
        </ng-container>
      </pf-card-header>
      <pf-card-body class="space-y-4">
        @if (o.blocked_reason) {
          <pf-notice tone="danger" title="The AI Judge cannot run">{{ o.blocked_reason }}</pf-notice>
        } @else {
          @for (w of o.ai_warnings; track w) {
            <pf-notice tone="warning">{{ w }}</pf-notice>
          }
          @if (!active() && o.start_problem) {
            <pf-notice tone="neutral">{{ o.start_problem }}</pf-notice>
          }
        }

        @if (active(); as run) {
          <div class="space-y-3">
            <div class="flex flex-wrap items-center gap-2">
              <pf-badge [tone]="tone(run.status)" [live]="run.status === 'running'">{{ run.status_label }}</pf-badge>
              <span class="text-[12.5px] text-fg-muted">Started {{ relative(run.started_at ?? run.created_at) }}</span>
            </div>
            <pf-meter [value]="run.completed_tasks" [max]="run.total_tasks > 1 ? run.total_tasks : 1" tone="ai" label="Judging progress">
              <span value><span class="num">{{ num(run.completed_tasks) }}</span> of <span class="num">{{ num(run.total_tasks) }}</span> criteria scored</span>
              <span value class="num">{{ num(run.progress * 100) }}%</span>
            </pf-meter>
            <pf-progress-lines [lines]="lines()" active />
            @if (run.status === 'waiting_for_model') {
              <pf-notice tone="warning" title="Waiting for the AI provider">
                Nothing is lost. The run keeps its place and continues when the provider answers.
                <button action pfButton size="sm" variant="secondary" [loading]="retry.isPending()" (click)="retry.mutate(run.id)"><svg lucideRefreshCw></svg>Retry now</button>
              </pf-notice>
            }
          </div>
        } @else if (latest(); as last) {
          <div class="space-y-2 text-[13.5px]">
            <div class="flex flex-wrap items-center gap-2">
              <pf-badge [tone]="tone(last.status)">{{ last.status_label }}</pf-badge>
              <span class="text-fg-muted">Finished {{ dateTime(last.finished_at ?? last.created_at) }}</span>
              @if (last.is_stale) {
                <pf-badge tone="warning">Out of date</pf-badge>
              }
            </div>
            @if (last.status_message) {
              <p class="text-fg-muted">{{ last.status_message }}</p>
            }
            @if (last.is_stale) {
              <pf-notice tone="warning">Investing was reopened after this run, so the scores no longer match the funding. Run the AI Judge again.</pf-notice>
            }
            @if (last.status === 'failed' && last.error) {
              <pf-notice tone="danger" title="The run failed">
                {{ last.error }}
                <button action pfButton size="sm" variant="secondary" [loading]="retry.isPending()" (click)="retry.mutate(last.id)">Retry</button>
              </pf-notice>
            }
            <p class="text-[12.5px] text-fg-subtle">
              {{ last.model_name }} ({{ last.provider }}), prompt {{ last.prompt_version }}, <span class="num">{{ num(last.input_tokens + last.output_tokens) }}</span> tokens
            </p>
          </div>
        } @else if (!o.start_problem && !o.blocked_reason) {
          <p class="text-[13.5px] text-fg-muted">
            The Judge reads each locked proposal and scores every rubric criterion. It must quote both the rubric and the proposal. Quotes that cannot be
            found word for word are escalated to you.
          </p>
        }
      </pf-card-body>
    </pf-card>
  `,
})
export class RunPanel {
  private readonly confirm = inject(ConfirmService);
  readonly campaignId = input.required<string>();
  readonly overview = input.required<JudgingOverview>();
  readonly liveMessage = input<string | null>(null);
  readonly hasResults = input(false);
  protected readonly num = num;
  protected readonly relative = relative;
  protected readonly dateTime = dateTime;

  protected readonly active = computed(() => this.overview().runs.find((r) => r.is_active) ?? null);
  protected readonly latest = computed(() => this.overview().runs[0] ?? null);
  protected readonly canStart = computed(() => this.overview().can_start_run && !this.overview().blocked_reason);
  protected readonly lines = computed(() => {
    const run = this.active();
    return run ? progressLines(run, this.liveMessage()) : [];
  });

  protected readonly start = injectJudgingMutation(() => this.campaignId(), (api) => judgingApi.startRun(api, this.campaignId()), {
    success: 'The AI Judge has started. You can leave this page.',
  });
  protected readonly retry = injectJudgingMutation(() => this.campaignId(), (api, runId: string) => judgingApi.retryRun(api, runId), {
    success: 'Trying the AI provider again.',
  });
  protected readonly cancel = injectJudgingMutation(() => this.campaignId(), (api, runId: string) => judgingApi.cancelRun(api, runId), {
    success: 'The run was cancelled.',
  });

  protected tone(status: string): BadgeTone {
    return RUN_TONE[status] ?? 'neutral';
  }

  protected async onStart(): Promise<void> {
    if (this.hasResults()) {
      const { confirmed } = await this.confirm.ask({
        title: 'Run the AI Judge again?',
        message:
          'Every criterion is scored again and the proposed awards are recalculated from the new run. Marks you entered by hand on the old run will not carry over.',
        confirmLabel: 'Run again',
      });
      if (!confirmed) return;
    }
    this.start.mutate(undefined);
  }

  protected async askCancel(runId: string): Promise<void> {
    const { confirmed } = await this.confirm.ask({
      title: 'Cancel this run?',
      message: 'Scores already saved are kept for the record, but no awards will be proposed from this run.',
      confirmLabel: 'Cancel run',
      tone: 'danger',
    });
    if (confirmed) this.cancel.mutate(runId);
  }
}
