import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, input, signal, type WritableSignal } from '@angular/core';
import { QueryClient, injectMutation } from '@tanstack/angular-query';
import { LucideCheck, LucideInfo, LucideListChecks, LucideShieldAlert, LucideX } from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../../core/api';
import { relative, time } from '../../../core/format';
import {
  injectCoachLimits,
  injectCoachSessions,
  injectSubmission,
  type CoachHint,
  type CoachRequest,
  type CoachSession,
} from '../../../core/queries/participant';
import { ToastService } from '../../../core/toast';
import { pluralize } from '../../../core/utils';
import { Badge, type BadgeTone } from '../../../ui/badge';
import { Button } from '../../../ui/button';
import { Card, CardBody, CardHeader, IconTile } from '../../../ui/card';
import { Meter } from '../../../ui/data';
import { Dialog } from '../../../ui/dialog';
import { Notice, ProgressLines, Skeleton, type ProgressLine } from '../../../ui/feedback';
import { Field, Input } from '../../../ui/field';
import { Tabs } from '../../../ui/menu';
import { QuoteBlock } from '../../../ui/quote';

/* A common shape for a fresh result and for a past session. */
type View = {
  id: string;
  mode: 'review' | 'ask';
  status: 'completed' | 'refused' | 'failed' | 'in_progress';
  at: string;
  question?: string | null;
  answer?: string | null;
  rubricQuote?: string | null;
  briefQuote?: string | null;
  refusal?: CoachSession['refusal'];
  items: CoachHint[];
  withheld: number;
  withheldNote?: string | null;
  neutralised?: number;
  error?: string | null;
  model: CoachSession['model'];
  boundary?: string;
  submissionId?: string | null;
};

const fromSession = (s: CoachSession): View => ({
  id: s.id,
  mode: s.mode,
  status: s.status,
  at: s.created_at,
  question: s.question,
  answer: s.answer,
  rubricQuote: s.rubric_quote,
  briefQuote: s.brief_quote,
  refusal: s.refusal,
  items: s.items ?? [],
  // review: how many hints the filter withheld; ask: whether the answer itself was withheld
  withheld: s.mode === 'ask' ? (s.answer_withheld ? 1 : 0) : (s.withheld ?? 0),
  withheldNote: s.withheld_note,
  neutralised: s.neutralised_passages,
  error: s.error,
  model: s.model,
  boundary: s.boundary_note,
  submissionId: s.submission_id,
});

/* The Coach answers in a background job: poll the session until it has finished. */
const POLL_FAST_MS = 1500; // the first half minute
const POLL_SLOW_MS = 3000; // after that (free AI services can take a minute or two)
const POLL_GIVE_UP_MS = 6 * 60_000; // the server stops trying after 5 minutes
const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

const GROUPS: { status: CoachHint['status']; title: string; tone: BadgeTone; text: string }[] = [
  { status: 'not_addressed', title: 'Not addressed', tone: 'danger', text: 'A marker would not find this in your draft.' },
  { status: 'thin', title: 'Thin', tone: 'warning', text: 'It is there, but a marker would want more.' },
  { status: 'addressed', title: 'Addressed', tone: 'success', text: 'A marker can find this.' },
];

const SEVERITY: Record<string, { label: string; tone: BadgeTone }> = {
  high: { label: 'High priority', tone: 'danger' },
  medium: { label: 'Medium priority', tone: 'warning' },
  low: { label: 'Low priority', tone: 'neutral' },
};

const REVIEW_STEPS = ['Reading the rubric', 'Reading your draft', 'Matching each criterion to your text', 'Checking every quote against its source'];
const ASK_STEPS = ['Reading your question', 'Looking in the rubric, the brief and your proposal', "Checking the answer against the Coach's rules"];

/** Questions the Coach answers well: a click puts one in the box. */
const EXAMPLES = [
  'Which part of our proposal is weakest against the rubric?',
  'What does criterion C1 expect us to show?',
  'What should our risk section cover?',
  'How is the proposal marked?',
];

/** One Coach result (a draft check or an answered question). */
@Component({
  selector: 'pf-coach-session',
  imports: [NgTemplateOutlet, Badge, Notice, QuoteBlock, LucideShieldAlert],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let v = view();
    @if (v.status === 'in_progress') {
      <p class="text-[13.5px] text-fg-muted" aria-live="polite">The Coach is still working on this. The answer appears here when it is ready.</p>
    } @else if (v.status === 'failed') {
      <pf-notice tone="danger" title="This request did not finish">{{ v.error ?? 'Something went wrong. It was not counted against your limit.' }}</pf-notice>
    } @else if (v.mode === 'ask') {
      <div class="space-y-3">
        @if (v.question) {
          <p class="text-[13.5px]"><span class="font-medium">You asked: </span>{{ v.question }}</p>
        }
        @if (v.status === 'refused' && v.refusal) {
          <div class="space-y-3 rounded-[var(--r-lg)] border border-warning-line bg-warning-soft p-3.5">
            <div class="flex items-center gap-2 text-[13.5px] font-semibold">
              <svg lucideShieldAlert class="size-4 text-warning" aria-hidden="true"></svg> The Coach cannot answer that
            </div>
            <dl class="space-y-2 text-[13.5px]">
              <div>
                <dt class="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">What you asked</dt>
                <dd>{{ v.refusal.asked }}</dd>
              </div>
              <div>
                <dt class="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Why it cannot help</dt>
                <dd>{{ v.refusal.why }}</dd>
              </div>
              <div>
                <dt class="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Try this instead</dt>
                <dd>{{ v.refusal.instead }}</dd>
              </div>
            </dl>
          </div>
        } @else if (v.withheld) {
          <pf-notice tone="warning" title="The answer was withheld">
            {{ v.withheldNote ?? "It broke the Coach's rules, so it is not shown. Try asking about one criterion, or run Check my draft." }}
          </pf-notice>
        } @else {
          <div class="space-y-2.5">
            @if (v.answer) {
              <p class="whitespace-pre-wrap text-[13.5px] leading-relaxed">{{ v.answer }}</p>
            }
            @if (v.rubricQuote) {
              <pf-quote source="The rubric says" tone="rubric">{{ v.rubricQuote }}</pf-quote>
            }
            @if (v.briefQuote) {
              <pf-quote source="The brief says" tone="brief">{{ v.briefQuote }}</pf-quote>
            }
          </div>
        }
        <ng-container *ngTemplateOutlet="modelLine" />
      </div>
    } @else {
      <div class="space-y-4">
        <p class="text-[13px] text-fg-muted">
          {{ v.submissionId ? 'Checked your uploaded proposal.' : 'Draft check.' }}
          <span class="num">{{ v.items.length }}</span> {{ v.items.length === 1 ? 'criterion' : 'criteria' }} reviewed.
        </p>
        @for (g of groups(); track g.status) {
          <section [attr.aria-label]="g.title">
            <div class="mb-2 flex flex-wrap items-center gap-2">
              <pf-badge [tone]="g.tone">{{ g.title }}</pf-badge>
              <span class="num text-[12.5px] text-fg-muted">{{ g.items.length }}</span>
              <span class="text-[12.5px] text-fg-subtle">{{ g.text }}</span>
            </div>
            <ul class="space-y-2.5">
              @for (h of g.items; track h.id) {
                <li class="space-y-2.5 rounded-[var(--r-lg)] border border-line bg-surface p-3.5">
                  <div class="flex flex-wrap items-center gap-2">
                    <h4 class="text-[14px] font-semibold">{{ h.criterion_title }}</h4>
                    <span class="num text-[12px] text-fg-subtle">{{ h.criterion_code }}</span>
                    @if (h.status !== 'addressed') {
                      <pf-badge [tone]="severity[h.severity].tone">{{ severity[h.severity].label }}</pf-badge>
                    }
                  </div>
                  <pf-quote source="The rubric says" tone="rubric">{{ h.rubric_quote }}</pf-quote>
                  <p class="text-[13.5px] leading-relaxed text-fg">{{ h.observation }}</p>
                  @if (h.question) {
                    <p class="text-[13.5px] leading-relaxed text-fg-muted"><span class="font-medium text-fg">A marker may ask: </span>{{ h.question }}</p>
                  }
                  @if (h.draft_quote) {
                    <pf-quote source="In your draft" tone="draft">{{ h.draft_quote }}</pf-quote>
                  }
                </li>
              }
            </ul>
          </section>
        }
        @if (v.items.length === 0) {
          <p class="text-[13.5px] text-fg-muted">The Coach returned no hints for this draft.</p>
        }
        @if (v.withheld > 0) {
          <pf-notice tone="neutral" [icon]="shieldIcon" [title]="v.withheld + ' ' + (v.withheld === 1 ? 'hint' : 'hints') + ' withheld by the integrity filter'">
            A hint is hidden when its quotation cannot be found word for word in the rubric or in your draft.
          </pf-notice>
        }
        @if (v.neutralised && v.neutralised > 0) {
          <pf-notice tone="warning" title="Some of your text was neutralised">
            {{ v.neutralised }} {{ v.neutralised === 1 ? 'passage' : 'passages' }} that read like instructions to an AI were replaced before the Coach read your draft.
          </pf-notice>
        }
        @if (v.boundary) {
          <p class="text-[12.5px] text-fg-subtle">{{ v.boundary }}</p>
        }
        <ng-container *ngTemplateOutlet="modelLine" />
      </div>
    }
    <ng-template #modelLine>
      <div class="flex flex-wrap items-center gap-2 text-[12px] text-fg-subtle">
        <span>{{ v.model.label }}</span>
        @if (v.model.offline) {
          <pf-badge tone="neutral" title="No outside AI service was used. This is the built-in checker.">Offline</pf-badge>
        }
        <span>· {{ relative(v.at) }}</span>
      </div>
    </ng-template>
  `,
})
export class CoachSessionView {
  readonly view = input.required<View>();
  protected readonly relative = relative;
  protected readonly severity = SEVERITY;
  protected readonly shieldIcon = LucideShieldAlert;
  protected readonly groups = computed(() =>
    GROUPS.map((g) => ({ ...g, items: this.view().items.filter((h) => h.status === g.status) })).filter((g) => g.items.length > 0),
  );
}

@Component({
  selector: 'pf-coach-panel',
  imports: [
    Badge,
    Button,
    Card,
    CardBody,
    CardHeader,
    IconTile,
    Meter,
    Notice,
    ProgressLines,
    Skeleton,
    Dialog,
    Field,
    Input,
    Tabs,
    CoachSessionView,
    LucideCheck,
    LucideInfo,
    LucideListChecks,
    LucideX,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header title="Pitch Coach" description="Helps you improve your own proposal against the rubric. It never writes your text.">
        <pf-icon-tile icon tone="ai"><svg lucideListChecks></svg></pf-icon-tile>
        <button actions pfButton size="sm" variant="ghost" (click)="infoOpen.set(true)" aria-haspopup="dialog">
          <svg lucideInfo></svg>What can it help with?
        </button>
      </pf-card-header>
      <pf-card-body class="space-y-4">
        @if (limits(); as l) {
          @if (!l.available) {
            <pf-notice tone="neutral" title="The Coach is not available right now">{{ l.reason ?? 'It is available while the campaign is open or in funding.' }}</pf-notice>
          } @else {
            <div>
              <pf-meter [value]="l.used" [max]="l.hourly_limit > 1 ? l.hourly_limit : 1" size="sm" [tone]="l.remaining === 0 ? 'danger' : 'ai'" label="Coach requests used this hour" />
              <p class="mt-1.5 text-[12.5px] text-fg-muted" aria-live="polite">
                <span class="num font-medium text-fg">{{ l.remaining }}</span> of <span class="num">{{ l.hourly_limit }}</span> requests left this hour.{{
                  l.remaining === 0 && l.resets_at ? ' You can ask again at ' + time(l.resets_at) + '.' : ''
                }}
              </p>
            </div>
          }
        } @else {
          <pf-skeleton class="h-8" />
        }

        <div>
          <pf-tabs [items]="tabs" [(value)]="tab" />
          <div role="tabpanel" [attr.aria-labelledby]="'tab-' + tab()" class="space-y-4 pt-5">
            @if (tab() === 'review') {
              <p class="text-[13.5px] leading-relaxed text-fg-muted">{{ proposalLine() }}</p>
              <button pfButton [loading]="review.isPending()" [disabled]="reviewDisabled()" (click)="review.mutate()">
                <svg lucideListChecks></svg>{{ latest()?.mode === 'review' ? 'Check my draft again' : 'Check my draft' }}
              </button>
              @if (review.isPending()) {
                <div class="space-y-2 rounded-[var(--r-lg)] border border-ai-line bg-ai-soft p-3.5">
                  <pf-progress-lines [lines]="reviewLines()" active />
                  @if (slow()) {
                    <p class="text-[12.5px] text-fg-muted" aria-live="polite">{{ slowNote }}</p>
                  }
                </div>
              }
            } @else {
              <pf-field
                label="Your question"
                htmlFor="coach-question"
                [error]="fieldError()"
                hint="Ask about the brief, the rubric or how to improve your proposal. The Coach gives direction, not wording."
              >
                <span aside class="num">{{ question().length }} / 800</span>
                <textarea
                  pfInput
                  id="coach-question"
                  rows="3"
                  maxlength="800"
                  [value]="question()"
                  (input)="question.set($any($event.target).value)"
                  placeholder="For example: which part of our proposal is weakest?"
                  [invalid]="!!fieldError()"
                ></textarea>
              </pf-field>
              <div class="flex flex-wrap gap-1.5" aria-label="Example questions">
                @for (e of examples; track e) {
                  <button type="button" class="rounded-full border border-line px-2.5 py-1 text-[12px] text-fg-muted hover:border-line-strong hover:bg-surface-2" (click)="question.set(e)">
                    {{ e }}
                  </button>
                }
              </div>
              <button pfButton [loading]="ask.isPending()" [disabled]="blocked() || review.isPending() || question().trim().length < 3" (click)="ask.mutate(question().trim())">Ask the Coach</button>
              @if (ask.isPending()) {
                <div class="space-y-2 rounded-[var(--r-lg)] border border-ai-line bg-ai-soft p-3.5">
                  <pf-progress-lines [lines]="askLines()" active />
                  @if (slow()) {
                    <p class="text-[12.5px] text-fg-muted" aria-live="polite">{{ slowNote }}</p>
                  }
                </div>
              }
            }
          </div>
        </div>

        @if (error()) {
          <pf-notice tone="danger" title="The Coach could not help this time">{{ error() }}</pf-notice>
        }

        @if (shown(); as v) {
          @if (!review.isPending() && !ask.isPending()) {
            <div class="border-t border-line pt-4" aria-live="polite"><pf-coach-session [view]="v" /></div>
          }
        }

        <pf-dialog [open]="infoOpen()" (openChange)="infoOpen.set($event)" title="What the Pitch Coach can help with" description="It helps you see where your own work falls short of the rubric. It never writes for you.">
          <div class="space-y-4 text-[13.5px] leading-relaxed">
            <section>
              <h3 class="mb-1.5 font-semibold">It can</h3>
              <ul class="space-y-1">
                @for (line of canDo; track line) {
                  <li class="flex gap-2"><svg lucideCheck class="mt-1 size-3.5 shrink-0 text-success" aria-hidden="true"></svg>{{ line }}</li>
                }
              </ul>
            </section>
            <section>
              <h3 class="mb-1.5 font-semibold">It will not</h3>
              <ul class="space-y-1">
                @for (line of willNot; track line) {
                  <li class="flex gap-2"><svg lucideX class="mt-1 size-3.5 shrink-0 text-danger" aria-hidden="true"></svg>{{ line }}</li>
                }
              </ul>
            </section>
            <section>
              <h3 class="mb-1.5 font-semibold">Good questions to ask</h3>
              <ul class="list-disc space-y-1 pl-5 text-fg-muted">
                @for (e of examples; track e) {
                  <li>{{ e }}</li>
                }
              </ul>
            </section>
            <p class="rounded-[var(--r)] bg-surface-2 px-3 py-2 text-[12.5px] text-fg-muted">
              Your team can make {{ limits()?.hourly_limit ?? 'a few' }} requests an hour. A declined question still counts; a request that fails because the AI service is down does not.
              Your requests are private to your team: your lecturer only sees how many were made.
            </p>
          </div>
        </pf-dialog>

        <div class="border-t border-line pt-3">
          <h3 class="mb-2 text-[13px] font-semibold">Your earlier requests</h3>
          @if (sessions.isLoading()) {
            <pf-skeleton class="h-10" />
          } @else if (history().length === 0) {
            <p class="text-[13px] text-fg-muted">Nothing yet. Your checks and questions are kept here for your team.</p>
          } @else {
            <ul class="space-y-1.5">
              @for (v of history(); track v.id) {
                <li>
                  <details class="group rounded-[var(--r)] border border-line">
                    <summary class="flex cursor-pointer list-none flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-[13px] [&::-webkit-details-marker]:hidden">
                      <pf-badge [tone]="v.mode === 'review' ? 'ai' : 'neutral'">{{ v.mode === 'review' ? 'Draft check' : 'Question' }}</pf-badge>
                      <span class="min-w-0 flex-1 truncate text-fg-muted">{{ summaryOf(v) }}</span>
                      @if (v.status === 'refused') {
                        <pf-badge tone="warning">Declined</pf-badge>
                      }
                      @if (v.status === 'failed') {
                        <pf-badge tone="danger">Failed</pf-badge>
                      }
                      @if (v.status === 'in_progress') {
                        <pf-badge tone="ai">Working</pf-badge>
                      }
                      <span class="text-fg-subtle">{{ relative(v.at) }}</span>
                    </summary>
                    <div class="border-t border-line p-3"><pf-coach-session [view]="v" /></div>
                  </details>
                </li>
              }
            </ul>
          }
        </div>
      </pf-card-body>
    </pf-card>
  `,
})
export class CoachPanel {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  private alive = true;
  readonly tid = input.required<string>();
  readonly canUse = input(false);
  protected readonly relative = relative;
  protected readonly time = time;
  protected readonly tabs = [
    { value: 'review', label: 'Check my draft' },
    { value: 'ask', label: 'Ask a question' },
  ];
  protected readonly examples = EXAMPLES;
  protected readonly canDo = [
    'Check your uploaded proposal against every rubric criterion and say what is missing or thin.',
    'Explain what the brief or a rubric criterion asks for.',
    'Tell you which part of your proposal to strengthen first, and what kind of evidence a marker looks for.',
    'Explain how the assignment is marked and how PitchFund works.',
  ];
  protected readonly willNot = [
    'Write, rewrite or polish any part of your proposal.',
    'Give market figures, prices or competitor names: finding them is part of your work.',
    'Predict your grade, or compare you with other teams.',
    'Answer questions that are not about this assignment.',
  ];

  private readonly limitsQuery = injectCoachLimits(this.tid);
  protected readonly sessions = injectCoachSessions(this.tid);
  private readonly submission = injectSubmission(this.tid);
  protected readonly limits = computed(() => this.limitsQuery.data());

  protected readonly tab = signal('review');
  protected readonly infoOpen = signal(false);
  protected readonly question = signal('');
  protected readonly latest = signal<View | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly fieldError = signal<string | null>(null);
  /** The request the panel is waiting for (kept out of the history list meanwhile). */
  private readonly pendingId = signal<string | null>(null);
  /** True once a request has run for 15 seconds: free AI services can be slow. */
  protected readonly slow = signal(false);
  protected readonly slowNote =
    'Still working. The free AI service can take a minute. You can leave this page: the answer is saved under "Your earlier requests".';
  private readonly reviewStep = signal(0);
  private readonly askStep = signal(0);

  private readonly proposal = computed(() => this.submission.data()?.current?.proposal ?? null);
  private readonly proposalReady = computed(() => this.proposal()?.status === 'ready');
  protected readonly blocked = computed(() => {
    const l = this.limits();
    return !this.canUse() || !l?.available || l.remaining <= 0;
  });
  protected readonly reviewDisabled = computed(() => this.blocked() || this.ask.isPending() || !this.proposalReady());
  protected readonly proposalLine = computed(() => {
    const p = this.proposal();
    if (this.proposalReady()) {
      return `The Coach reads your uploaded proposal, ${p?.filename}, and tells you criterion by criterion what a marker would find missing.`;
    }
    if (p?.status === 'processing') return 'Your proposal is still being read. Try again in a moment.';
    return 'Upload your proposal first (under Your submission). The Coach then checks it against every rubric criterion.';
  });
  protected readonly history = computed(() =>
    (this.sessions.data()?.sessions ?? [])
      .filter((s) => s.id !== this.latest()?.id && s.id !== this.pendingId())
      .map(fromSession),
  );
  protected readonly shown = computed(() => {
    const l = this.latest();
    return l && l.mode === this.tab() ? l : null;
  });
  protected readonly reviewLines = computed(() => this.lines(REVIEW_STEPS, this.reviewStep()));
  protected readonly askLines = computed(() => this.lines(ASK_STEPS, this.askStep()));

  protected readonly review = injectMutation(() => ({
    mutationFn: () => this.request(`/teams/${this.tid()}/coach/review`, undefined),
    onMutate: () => this.started(),
    onSuccess: (s: CoachSession) => {
      this.finished(s);
      if (s.status === 'completed') this.toast.success('Your draft check is ready.');
    },
    onError: (e: Error) => this.failed(e),
  }));

  protected readonly ask = injectMutation(() => ({
    mutationFn: (asked: string) => this.request(`/teams/${this.tid()}/coach/ask`, { question: asked }),
    onMutate: () => this.started(),
    onSuccess: (s: CoachSession, asked: string) => {
      this.finished(s);
      // Empty the box only if it still holds the question just answered: a student who typed
      // the next question while waiting must not lose it.
      if (s.status === 'completed' && this.question().trim() === asked) this.question.set('');
    },
    onError: (e: Error) => this.failed(e),
  }));

  constructor() {
    inject(DestroyRef).onDestroy(() => (this.alive = false));
    // Step through the progress lines while a request runs (the worker answers in one go).
    this.stepper(() => this.review.isPending(), this.reviewStep, REVIEW_STEPS.length);
    this.stepper(() => this.ask.isPending(), this.askStep, ASK_STEPS.length);
    effect((onCleanup) => {
      if (!this.review.isPending() && !this.ask.isPending()) return;
      const t = setTimeout(() => this.slow.set(true), 15_000);
      onCleanup(() => {
        clearTimeout(t);
        this.slow.set(false);
      });
    });
  }

  /**
   * Sends the request, then polls the session until the worker has stored the answer.
   * The POST answers at once (HTTP 202, status in_progress), so no web request ever waits
   * for the AI model; a question the boundary rules refuse comes back final (HTTP 200).
   */
  private async request(path: string, body: unknown): Promise<CoachSession> {
    const accepted = await this.api.post<CoachRequest>(path, body);
    this.qc.setQueryData(['coach-limits', this.tid()], accepted.limits);
    let session: CoachSession = accepted;
    this.pendingId.set(session.id);
    const began = Date.now();
    while (session.status === 'in_progress' && this.alive) {
      const waited = Date.now() - began;
      if (waited > POLL_GIVE_UP_MS) {
        throw new Error('The Coach is taking much longer than usual. Its answer will appear under "Your earlier requests" when it is ready.');
      }
      await sleep(waited < 30_000 ? POLL_FAST_MS : POLL_SLOW_MS);
      session = await this.api.get<CoachSession>(`/teams/${this.tid()}/coach/sessions/${session.id}`);
    }
    return session;
  }

  private started(): void {
    this.error.set(null);
    this.fieldError.set(null);
  }

  private finished(s: CoachSession): void {
    this.latest.set(fromSession(s));
    this.pendingId.set(null);
    // A request that failed is not counted (FR12), so read the allowance again.
    void this.qc.invalidateQueries({ queryKey: ['coach-limits', this.tid()] });
    void this.qc.invalidateQueries({ queryKey: ['coach-sessions', this.tid()] });
  }

  private stepper(running: () => boolean, step: WritableSignal<number>, steps: number): void {
    effect((onCleanup) => {
      if (!running()) return;
      const t = setInterval(() => step.update((s) => Math.min(s + 1, steps - 1)), 2500);
      onCleanup(() => {
        clearInterval(t);
        step.set(0);
      });
    });
  }

  private lines(labels: string[], step: number): ProgressLine[] {
    return labels.map((text, i) => ({ text, state: i < step ? 'done' : i === step ? 'active' : 'pending' }));
  }

  private failed(e: unknown): void {
    this.pendingId.set(null);
    void this.qc.invalidateQueries({ queryKey: ['coach-limits', this.tid()] });
    void this.qc.invalidateQueries({ queryKey: ['coach-sessions', this.tid()] });
    if (e instanceof ApiError && e.field) this.fieldError.set(e.message);
    else this.error.set(errorMessage(e));
  }

  protected summaryOf(v: View): string {
    if (v.mode === 'ask') return v.question ?? '';
    if (v.status === 'failed') return 'Did not finish';
    if (v.status === 'in_progress') return 'Still working';
    return `${pluralize(v.items.length, 'hint')}${v.withheld ? `, ${v.withheld} withheld` : ''}`;
  }
}
