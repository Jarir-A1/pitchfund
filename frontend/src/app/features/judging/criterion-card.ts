import { ChangeDetectionStrategy, Component, computed, input, output, signal } from '@angular/core';
import { LucidePencil, LucidePenLine, LucideShieldCheck, LucideShieldOff } from '@lucide/angular';
import { ApiError, errorMessage } from '../../core/api';
import { dateTime, score as fmtScore } from '../../core/format';
import { OVERRIDE_REASONS, injectJudgingMutation, judgingApi, type OverrideRequest, type ScorecardCriterion } from '../../core/queries/judging';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody } from '../../ui/card';
import { Meter } from '../../ui/data';
import { Dialog } from '../../ui/dialog';
import { Notice } from '../../ui/feedback';
import { Autofocus, Field, Input, InputGroup } from '../../ui/field';
import { HighlightedText, QuoteBlock } from '../../ui/quote';

function flagLabel(flag: string): string {
  const f = flag.toLowerCase();
  if (f.includes('stuff')) return 'Possible keyword stuffing';
  if (f.includes('neutral')) return 'Near neutralised text';
  const s = flag.replace(/_/g, ' ');
  return s.charAt(0).toUpperCase() + s.slice(1);
}

type ReasonCategory = OverrideRequest['reason_category'];
type OverrideErrors = { score?: string; reason?: string; general?: string };

/** Override a verified score, or mark an escalated criterion by hand (mark mode). Create it only while open. */
@Component({
  selector: 'pf-override-dialog',
  imports: [Dialog, Button, Field, Input, InputGroup, Autofocus, Notice],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @let c = criterion();
    <pf-dialog [open]="true" (openChange)="!$event && closed.emit()" [title]="title()" [description]="description()" form (submitted)="submit()">
      <div class="space-y-4">
        @if (errors().general) {
          <pf-notice tone="danger">{{ errors().general }}</pf-notice>
        }
        <pf-field [label]="'New score (out of ' + c.max_score + ')'" [htmlFor]="baseId + '-score'" [error]="errors().score" required>
          <pf-input-group [leading]="false" trailing>
            <input
              pfInput
              pfAutofocus
              [id]="baseId + '-score'"
              type="number"
              inputmode="decimal"
              min="0"
              [max]="c.max_score"
              step="0.01"
              [value]="value()"
              [invalid]="!!errors().score"
              (input)="value.set($any($event.target).value)"
            />
            <span trailing class="pr-2 text-[12.5px] text-fg-subtle">/ {{ c.max_score }}</span>
          </pf-input-group>
        </pf-field>
        @if (!isMark()) {
          <pf-field label="Reason category" [htmlFor]="baseId + '-cat'" required>
            <select pfInput [id]="baseId + '-cat'" (change)="category.set($any($event.target).value)">
              @for (r of reasons; track r.value) {
                <option [value]="r.value" [selected]="r.value === category()">{{ r.label }}</option>
              }
            </select>
          </pf-field>
        }
        <pf-field label="Reason" [htmlFor]="baseId + '-reason'" [error]="errors().reason" hint="Saved in the audit log. Students never see this text." required>
          <textarea pfInput [id]="baseId + '-reason'" rows="3" [value]="text()" [invalid]="!!errors().reason" (input)="text.set($any($event.target).value)"></textarea>
        </pf-field>
      </div>
      <ng-container footer>
        <button pfButton type="button" variant="ghost" (click)="closed.emit()">Cancel</button>
        <button pfButton type="submit" [loading]="save.isPending()">{{ isMark() ? 'Save mark' : 'Save override' }}</button>
      </ng-container>
    </pf-dialog>
  `,
})
export class OverrideDialog {
  readonly campaignId = input.required<string>();
  readonly teamId = input.required<string>();
  readonly criterion = input.required<ScorecardCriterion>();
  readonly mode = input.required<'override' | 'mark'>();
  readonly closed = output<void>();

  protected readonly reasons = OVERRIDE_REASONS.filter((r) => r.value !== 'escalated_manual_mark');
  protected readonly isMark = computed(() => this.mode() === 'mark');
  protected readonly value = signal('');
  protected readonly category = signal<ReasonCategory>('evidence_misread');
  protected readonly text = signal('');
  protected readonly errors = signal<OverrideErrors>({});
  protected baseId = '';

  ngOnInit(): void {
    const c = this.criterion();
    this.baseId = `override-${c.criterion_id}`;
    this.value.set(c.effective_score !== null && c.effective_score !== undefined ? String(c.effective_score) : '');
    this.category.set(this.isMark() ? 'escalated_manual_mark' : 'evidence_misread');
  }

  /** Changing an existing hand mark still uses mark mode, because the criterion stays escalated. */
  protected readonly title = computed(() => {
    const c = this.criterion();
    const remark = this.isMark() && c.overridden;
    return remark ? `Change your mark for ${c.code}` : this.isMark() ? `Mark ${c.code} by hand` : `Override ${c.code} score`;
  });
  protected readonly description = computed(() => {
    const c = this.criterion();
    if (this.isMark() && c.overridden) {
      return `Your current mark is ${fmtScore(c.effective_score, c.max_score)}. Enter the new score and say why it changed.`;
    }
    if (this.isMark()) return 'The AI could not find a quotation it could verify. Give your own score for this criterion.';
    return `${c.title}. The AI scored ${fmtScore(c.ai_score, c.max_score)}. Your score replaces it in the totals.`;
  });

  protected readonly save = injectJudgingMutation(
    () => this.campaignId(),
    (api, body: OverrideRequest) => judgingApi.override(api, this.criterion().score_id as string, body),
    {
      success: () => (this.isMark() ? 'Your mark was saved.' : 'The score was overridden.'),
      also: () => [['judging', this.campaignId(), 'scorecard', this.teamId()]],
    },
  );

  protected submit(): void {
    const c = this.criterion();
    const raw = this.value();
    const n = Number(raw);
    const next: OverrideErrors = {};
    if (raw.trim() === '' || Number.isNaN(n)) next.score = 'Enter a score.';
    else if (n < 0 || n > c.max_score) next.score = `Enter a score between 0 and ${c.max_score}.`;
    else if (Math.abs(Math.round(n * 100) / 100 - n) > 1e-9) next.score = 'Use at most two decimal places.';
    if (this.text().trim().length < 3) next.reason = 'Write a short reason (at least 3 characters).';
    this.errors.set(next);
    if (next.score || next.reason || !c.score_id) return;
    this.save.mutate(
      { new_score: n, reason_category: this.category(), reason_text: this.text().trim() },
      {
        onSuccess: () => this.closed.emit(),
        onError: (err: Error) => {
          if (err instanceof ApiError && err.field === 'new_score') this.errors.set({ score: err.message });
          else if (err instanceof ApiError && err.field === 'reason_text') this.errors.set({ reason: err.message });
          else this.errors.set({ general: errorMessage(err) });
        },
      },
    );
  }
}

@Component({
  selector: 'pf-criterion-card',
  imports: [Badge, Button, Card, CardBody, Meter, Notice, HighlightedText, QuoteBlock, OverrideDialog, LucidePencil, LucidePenLine, LucideShieldCheck, LucideShieldOff],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let c = criterion();
    <pf-card>
      <pf-card-body class="space-y-4">
        <div class="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <pf-badge tone="outline">{{ c.code }}</pf-badge>
              <h3 class="text-[15px] font-semibold">{{ c.title }}</h3>
              @if (c.status === 'verified') {
                <pf-badge tone="success"><svg lucideShieldCheck></svg>Verified</pf-badge>
              }
              @if (escalated() && !c.overridden) {
                <pf-badge tone="danger"><svg lucideShieldOff></svg>Escalated</pf-badge>
              }
              @if (c.overridden) {
                <pf-badge tone="primary"><svg lucidePenLine></svg>Overridden</pf-badge>
              }
              @if (c.status === 'not_scored') {
                <pf-badge>Not scored</pf-badge>
              }
            </div>
            <p class="mt-1 text-[12.5px] text-fg-subtle">Weight {{ round(c.weight * 100) }}% of the rubric</p>
          </div>
          <div class="w-full sm:w-52">
            <div class="flex items-baseline justify-between">
              <span class="text-[12px] text-fg-subtle">Score</span>
              <span class="num text-[18px] font-semibold">{{ fmtScore(shown(), c.max_score) }}</span>
            </div>
            <pf-meter [value]="shown() ?? 0" [max]="c.max_score" [tone]="shown() === null ? 'neutral' : 'primary'" size="md" [label]="c.title + ' score'" />
            @if (c.overridden) {
              <p class="num mt-1 text-right text-[12px] text-fg-subtle">AI scored {{ fmtScore(c.ai_score, c.max_score) }}</p>
            }
          </div>
        </div>

        @if (escalated()) {
          <pf-notice tone="danger" title="No verifiable quotation found">
            After {{ c.attempts }} {{ c.attempts === 1 ? 'attempt' : 'attempts' }} the AI could not quote the rubric and the proposal word for word.
            {{ c.overridden ? 'You have marked this criterion by hand.' : 'Mark this criterion yourself before you publish.' }}
          </pf-notice>
        }

        @if (c.rubric_quote && c.proposal_quote) {
          <div class="grid grid-cols-1 gap-3 xl:grid-cols-2">
            <pf-quote tone="rubric" source="Rubric level matched">{{ c.rubric_quote }}</pf-quote>
            <pf-quote tone="proposal" source="Proposal evidence">
              {{ c.proposal_quote }}
              @if (c.char_start !== null && c.char_start !== undefined) {
                <span meta>characters {{ c.char_start }}-{{ c.char_end }}</span>
              }
            </pf-quote>
          </div>
        }

        @if (c.context; as ctx) {
          <div>
            <div class="mb-1 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">In context in the proposal</div>
            <div class="rounded-[var(--r)] border border-line bg-surface px-3 py-2.5">
              <pf-highlighted-text [text]="ctx.text" [ranges]="[{ start: ctx.quote_start, end: ctx.quote_end, label: 'The quoted passage' }]" />
            </div>
          </div>
        }

        @if (c.flags.length > 0) {
          <div class="flex flex-wrap items-center gap-1.5">
            @for (f of c.flags; track f) {
              <pf-badge tone="warning">{{ flagLabel(f) }}</pf-badge>
            }
          </div>
        }

        @if (c.attempts > 0) {
          <details class="group text-[13px]">
            <summary class="cursor-pointer select-none text-fg-muted hover:text-fg">
              {{ c.attempts }} {{ c.attempts === 1 ? 'attempt' : 'attempts' }}{{ c.failure_log.length > 0 ? ', ' + c.failure_log.length + ' failed the quote check' : '' }}
            </summary>
            @if (c.failure_log.length === 0) {
              <p class="mt-2 text-fg-muted">The first answer passed the quote check.</p>
            } @else {
              <ol class="mt-2 space-y-1.5">
                @for (f of c.failure_log; track $index; let i = $index) {
                  <li class="rounded-[var(--r)] bg-surface-2 px-2.5 py-1.5 text-fg-muted">
                    <span class="font-medium text-fg">Attempt {{ f.attempt ?? i + 1 }}.</span> {{ f.message }}
                  </li>
                }
              </ol>
            }
          </details>
        }

        @if (c.overrides.length > 0) {
          <div>
            <div class="mb-1 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Override history</div>
            <ul class="divide-y divide-line rounded-[var(--r)] border border-line text-[13px]">
              @for (o of c.overrides; track o.id) {
                <li class="px-3 py-2">
                  <div class="flex flex-wrap items-baseline justify-between gap-2">
                    <span class="num font-medium">{{ o.previous_score === null ? 'Unmarked' : fmtScore(o.previous_score) }} to {{ fmtScore(o.new_score, c.max_score) }}</span>
                    <span class="text-[12px] text-fg-subtle">{{ o.created_by_name ?? 'A lecturer' }}, {{ dateTime(o.created_at) }}</span>
                  </div>
                  <p class="text-fg-muted">{{ reasonLabel(o.reason_category) }}{{ o.reason_text ? ': ' + o.reason_text : '' }}</p>
                </li>
              }
            </ul>
          </div>
        }

        @if (canEdit() && c.score_id) {
          <div class="flex justify-end">
            @if (escalated()) {
              <!-- An escalated criterion is always marked by hand, even when it already has a mark. -->
              <button pfButton size="sm" [variant]="c.overridden ? 'secondary' : 'primary'" (click)="dialog.set('mark')">
                <svg lucidePencil></svg>{{ c.overridden ? 'Change your mark' : 'Mark manually' }}
              </button>
            } @else {
              <button pfButton size="sm" variant="secondary" (click)="dialog.set('override')"><svg lucidePencil></svg>Override score</button>
            }
          </div>
        }
      </pf-card-body>
    </pf-card>
    @if (dialog(); as mode) {
      <pf-override-dialog [campaignId]="campaignId()" [teamId]="teamId()" [criterion]="c" [mode]="mode" (closed)="dialog.set(null)" />
    }
  `,
})
export class CriterionCard {
  readonly campaignId = input.required<string>();
  readonly teamId = input.required<string>();
  readonly criterion = input.required<ScorecardCriterion>();
  readonly canEdit = input(false);
  protected readonly dialog = signal<null | 'override' | 'mark'>(null);
  protected readonly fmtScore = fmtScore;
  protected readonly dateTime = dateTime;
  protected readonly flagLabel = flagLabel;
  protected readonly round = Math.round;
  protected readonly escalated = computed(() => this.criterion().status === 'escalated');
  protected readonly shown = computed(() => this.criterion().effective_score ?? null);

  protected reasonLabel(category: string): string {
    return OVERRIDE_REASONS.find((r) => r.value === category)?.label ?? category;
  }
}
