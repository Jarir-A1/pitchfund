import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, ElementRef, Injector, afterNextRender, computed, inject, input, signal } from '@angular/core';
import { Router } from '@angular/router';
import { QueryClient, injectMutation } from '@tanstack/angular-query';
import { LucideArrowLeft, LucideArrowRight, LucideCheck, LucideCopy, LucidePencil } from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../core/api';
import type { components } from '../../core/api-types';
import { AuthService } from '../../core/auth';
import { date, money, num } from '../../core/format';
import {
  BACKER_VISIBILITY,
  FUNDING_VISIBILITY,
  SCORING_MODES,
  campaignKeys,
  injectCampaigns,
  labelOf,
  noticePreview,
  type CampaignDetail,
} from '../../core/queries/campaign';
import { ToastService } from '../../core/toast';
import { cn } from '../../core/utils';
import { injectCrumbs } from '../../shell/shell-state';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { KV, Meter } from '../../ui/data';
import { Notice } from '../../ui/feedback';
import { Field, Input, Segmented, Switch } from '../../ui/field';
import { PageHeader, Split } from '../../ui/page';
import { Help, Panel } from './common';
import { ChoiceList, NumberField } from './form-bits';
import { campaignHref } from './paths';
import {
  WIZARD_STEPS,
  defaultForm,
  formKeyOfField,
  stepOfField,
  toPayload,
  validateStep,
  weights,
  type Errors,
  type WizardForm,
  type WizardStepKey,
} from './wizard-model';

type CloneResult = components['schemas']['CloneResult'];

@Component({
  selector: 'pf-campaign-wizard',
  imports: [
    NgTemplateOutlet,
    LucideArrowLeft,
    LucideArrowRight,
    LucideCheck,
    LucideCopy,
    LucidePencil,
    Button,
    Card,
    CardBody,
    CardHeader,
    ...KV,
    Meter,
    Notice,
    Field,
    Input,
    Segmented,
    Switch,
    PageHeader,
    Split,
    Help,
    Panel,
    ChoiceList,
    NumberField,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-page-header
      title="Create a campaign"
      description="Six short steps. You can change most things later, and nothing is visible to students until you open the campaign."
    />

    @if (previous().length > 0) {
      <pf-card class="mb-5">
        <pf-card-body class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <div class="text-[14px] font-medium">How do you want to start?</div>
            <p class="mt-0.5 text-[13px] text-fg-muted">Copy a previous campaign to reuse its rules, rubric and brief for a new cohort.</p>
          </div>
          <pf-segmented label="How to start" [(value)]="mode" [options]="modeOptions" />
        </pf-card-body>
      </pf-card>
    }

    @if (mode() === 'clone') {
      <pf-card>
        <pf-card-header title="Copy a previous campaign" description="The new campaign is a draft. Teams, investors, funding and results are not copied.">
          <svg icon lucideCopy class="size-4 text-fg-subtle" aria-hidden="true"></svg>
        </pf-card-header>
        <pf-card-body class="max-w-[640px] space-y-5">
          <pf-field label="Campaign to copy" htmlFor="cl-from" required>
            <select pfInput id="cl-from" [value]="cloneFrom()" (change)="cloneFrom.set($any($event.target).value)">
              <option value="">Choose a campaign</option>
              @for (c of previous(); track c.id) {
                <option [value]="c.id" [selected]="c.id === cloneFrom()">{{ c.title }} ({{ c.status_label }}, {{ date(c.created_at) }})</option>
              }
            </select>
          </pf-field>
          <pf-field label="Title of the new campaign" htmlFor="cl-title" required>
            <input
              pfInput
              id="cl-title"
              [value]="cloneTitle()"
              (input)="cloneTitle.set($any($event.target).value)"
              placeholder="ENT302 Venture Lab, next semester"
              autocomplete="off"
            />
          </pf-field>
          @if (cloneError()) {
            <pf-notice tone="danger">{{ cloneError() }}</pf-notice>
          }
          <div class="flex gap-2">
            <button pfButton (click)="submitClone()" [loading]="clone.isPending()">Create copy</button>
            <button pfButton variant="ghost" (click)="router.navigateByUrl('/lecturer')">Cancel</button>
          </div>
        </pf-card-body>
      </pf-card>
    } @else {
      <nav aria-label="Steps" class="mb-6">
        <ol class="flex gap-1 overflow-x-auto border-b border-line pb-px">
          @for (s of steps; track s.key; let i = $index) {
            @let current = i === stepIndex();
            @let done = i < stepIndex() || (i <= reached() && !current);
            @let clickable = i <= reached();
            <li class="shrink-0">
              <button type="button" [disabled]="!clickable" (click)="goTo(i)" [attr.aria-current]="current ? 'step' : null" [class]="stepTabClass(current, clickable)">
                <span [class]="stepDotClass(current, done)">
                  @if (done && !current) {
                    <svg lucideCheck class="size-3" [strokeWidth]="3" aria-hidden="true"></svg>
                  } @else {
                    {{ i + 1 }}
                  }
                </span>
                <span class="hidden sm:inline">{{ s.label }}</span>
                <span class="sr-only sm:hidden">{{ s.label }}</span>
              </button>
            </li>
          }
        </ol>
        <p class="mt-3 text-[13px] text-fg-muted sm:hidden">Step {{ stepIndex() + 1 }} of {{ steps.length }}: {{ step().label }}</p>
      </nav>

      @let form = f();
      @let e = errors();
      @switch (step().key) {
        @case ('details') {
          <pf-split>
            <pf-panel main title="Campaign details" description="Students and investors see the title and description on their pages.">
              <pf-field label="Campaign title" required [error]="e.title" htmlFor="c-title">
                <input pfInput id="c-title" [value]="form.title" (input)="set('title', $any($event.target).value)" [invalid]="!!e.title" placeholder="ENT302 Venture Lab" autocomplete="off" />
              </pf-field>
              <pf-field label="Module code" hint="Optional. For example ENT302." [error]="e.module_code" htmlFor="c-code">
                <input pfInput id="c-code" class="max-w-[220px]" [value]="form.module_code" (input)="set('module_code', $any($event.target).value)" [invalid]="!!e.module_code" />
              </pf-field>
              <pf-field label="What are students pitching?" hint="One or two sentences. Students read this in their project room." [error]="e.description" htmlFor="c-desc">
                <textarea pfInput id="c-desc" rows="4" [value]="form.description" (input)="set('description', $any($event.target).value)" [invalid]="!!e.description"></textarea>
              </pf-field>
              <div class="grid gap-4 sm:grid-cols-2">
                <pf-field label="Opens" htmlFor="c-open" [error]="e.opens_on">
                  <input pfInput id="c-open" type="date" [value]="form.opens_on" (input)="set('opens_on', $any($event.target).value)" [invalid]="!!e.opens_on" />
                </pf-field>
                <pf-field label="Closes" htmlFor="c-close" [error]="e.closes_on" hint="The planned deadline. You still close the campaign yourself.">
                  <input pfInput id="c-close" type="date" [value]="form.closes_on" (input)="set('closes_on', $any($event.target).value)" [invalid]="!!e.closes_on" />
                </pf-field>
              </div>
            </pf-panel>
            <pf-help aside title="Before you start">
              <p>The campaign begins as a draft. Nobody but you can see it until you open it.</p>
              <p>Next you will set the funding rules, choose how funding affects scoring and decide what students can see.</p>
              <p>You add the rubric, teams and investors after creating the campaign.</p>
            </pf-help>
          </pf-split>
        }
        @case ('funding') {
          <pf-split>
            <pf-panel main title="Funding rules" description="Every student and investor gets a wallet of virtual dollars. These rules cannot change once the investment window opens.">
              <div class="grid gap-5 sm:grid-cols-2">
                <pf-number-field inputId="c-sb" label="Student balance" prefix="V$" [value]="form.student_opening_balance" (valueChange)="set('student_opening_balance', $event)" [error]="e.student_opening_balance" hint="Each student starts with this much." />
                <pf-number-field inputId="c-ib" label="Investor balance" prefix="V$" [value]="form.investor_opening_balance" (valueChange)="set('investor_opening_balance', $event)" [error]="e.investor_opening_balance" hint="Alumni and industry guests start with this much." />
                <pf-number-field inputId="c-cap" label="Cap per team" prefix="V$" [value]="form.investment_cap" (valueChange)="set('investment_cap', $event)" [error]="e.investment_cap" hint="The most one person can put into a single team." />
                <pf-number-field inputId="c-min" label="Teams to back at least" [value]="form.min_distinct_allocations" (valueChange)="set('min_distinct_allocations', $event)" [error]="e.min_distinct_allocations" [max]="100" hint="A wallet counts as complete after backing this many different teams." />
              </div>
              <pf-switch
                [checked]="form.exclude_incomplete_wallets"
                (checkedChange)="set('exclude_incomplete_wallets', $event)"
                label="Leave out incomplete wallets"
                description="Money from wallets that did not back enough teams does not count towards the funding signal in scoring."
              />
            </pf-panel>
            <pf-help aside title="What this means">
              <p>
                With a cap of <span class="num font-medium text-fg">{{ money(cap()) }}</span> and a balance of
                <span class="num font-medium text-fg">{{ money(balance()) }}</span>, a student must back at least
                <span class="num font-medium text-fg">{{ num(minTeams()) }}</span> {{ minTeams() === 1 ? 'team' : 'teams' }} to spend everything.
              </p>
              <p>A lower cap spreads money across more teams. A single backer then cannot decide the result.</p>
              @if (cap() > balance() && balance() > 0) {
                <pf-notice tone="warning">The cap is higher than the student balance, so it will never apply to students.</pf-notice>
              }
            </pf-help>
          </pf-split>
        }
        @case ('scoring') {
          <pf-split>
            <pf-panel main title="Scoring" description="Choose whether funding is part of the grade or a prize of its own.">
              <pf-choice-list label="Scoring mode" [value]="form.scoring_mode" (valueChange)="set('scoring_mode', $event)" [options]="scoringModes" />
              @if (form.scoring_mode === 'graded') {
                <div class="space-y-3 rounded-[var(--r)] border border-line bg-surface-2 p-4">
                  <div class="flex items-baseline justify-between gap-3">
                    <label for="c-fw" class="text-[13px] font-medium">Funding weight</label>
                    <span class="num text-[13px] text-fg-muted">Rubric {{ rubricPercent() }}% · Funding {{ form.funding_percent }}%</span>
                  </div>
                  <input
                    id="c-fw"
                    type="range"
                    min="0"
                    max="50"
                    step="5"
                    [value]="form.funding_percent"
                    (input)="set('funding_percent', +$any($event.target).value)"
                    class="w-full"
                    style="accent-color: var(--primary)"
                    [attr.aria-valuetext]="form.funding_percent + ' percent funding, ' + (100 - form.funding_percent) + ' percent rubric'"
                  />
                  <div class="flex justify-between text-[11.5px] text-fg-subtle" aria-hidden="true">
                    <span>0%</span>
                    <span>10% (suggested)</span>
                    <span>50%</span>
                  </div>
                  @if (form.funding_percent > 10) {
                    <pf-notice tone="warning" title="Above the usual range">
                      Most lecturers in the survey chose 10% or less. A higher funding weight lets popularity count for more than the quality of the work.
                    </pf-notice>
                  }
                </div>
              } @else {
                <pf-notice tone="info" title="Funding stays outside the grade">The rubric decides the score. The team with the most funding wins a separate funding prize.</pf-notice>
              }
            </pf-panel>
            <pf-card aside>
              <pf-card-header title="What the survey found" description="Project survey of students and lecturers" />
              <pf-card-body class="space-y-5">
                <div>
                  <div class="flex items-baseline justify-between">
                    <span class="num text-[22px] font-semibold">56.0%</span>
                    <span class="text-[12.5px] text-fg-muted">of students</span>
                  </div>
                  <pf-meter [value]="56" [max]="100" tone="primary" size="sm" label="Students who want funding outside the grade" class="mt-2" />
                  <p class="mt-2 text-[13px] text-fg-muted">want funding kept outside the grade.</p>
                </div>
                <div>
                  <div class="flex items-baseline justify-between">
                    <span class="num text-[22px] font-semibold">4 of 7</span>
                    <span class="text-[12.5px] text-fg-muted">of lecturers</span>
                  </div>
                  <pf-meter [value]="4" [max]="7" tone="primary" size="sm" label="Lecturers who chose 10% or less" class="mt-2" />
                  <p class="mt-2 text-[13px] text-fg-muted">chose a funding weight of 10% or less.</p>
                </div>
                <p class="border-t border-line pt-3 text-[12.5px] leading-relaxed text-fg-subtle">
                  That is why the default is a 90% rubric and 10% funding. Separate prize goes further and keeps funding out of the grade completely.
                </p>
              </pf-card-body>
            </pf-card>
          </pf-split>
        }
        @case ('visibility') {
          <pf-split>
            <pf-panel main title="Visibility and privacy" description="These choices protect early backers from being copied and protect teams from being judged on popularity.">
              <div class="space-y-2">
                <div class="text-[13px] font-medium">Funding totals</div>
                <pf-choice-list label="Funding totals" [value]="form.funding_visibility" (valueChange)="set('funding_visibility', $event)" [options]="fundingVisibility" />
                @if (form.funding_visibility === 'hidden_until_threshold') {
                  <pf-number-field
                    inputId="c-thr"
                    label="Investments before totals show"
                    [value]="form.funding_threshold"
                    (valueChange)="set('funding_threshold', $event)"
                    [error]="e.funding_threshold"
                    [max]="100000"
                    hint="Totals appear after this many investments have been placed."
                  />
                }
              </div>
              <div class="space-y-2">
                <div class="text-[13px] font-medium">Who can see backers</div>
                <pf-choice-list label="Backer visibility" [value]="form.backer_visibility" (valueChange)="set('backer_visibility', $event)" [options]="backerVisibility" />
              </div>
              <div class="space-y-4 border-t border-line pt-5">
                <pf-switch [checked]="form.anonymised_display" (checkedChange)="set('anonymised_display', $event)" label="Show teams by code" description="Pitch cards show Team T04 instead of team names and members, so backing is based on the idea." />
                <pf-switch [checked]="form.external_investors_enabled" (checkedChange)="set('external_investors_enabled', $event)" label="Allow external investors" description="You can invite alumni and industry guests with their own wallets." />
                <pf-switch [checked]="form.show_ranking_to_participants" (checkedChange)="set('show_ranking_to_participants', $event)" label="Show the ranking after publication" description="Once you publish, students see where their team placed. Never while the campaign runs." />
              </div>
            </pf-panel>
            <pf-help aside title="Good to know">
              <p>Nobody sees a leaderboard while funding is open. Teams see their own totals only if you choose live totals.</p>
              <p>You can change these settings later. After the campaign leaves draft, every change asks for a reason and is written to the audit trail.</p>
            </pf-help>
          </pf-split>
        }
        @case ('notice') {
          <pf-split>
            <pf-panel main title="Data notice and retention" description="Every participant reads and accepts this notice before using the campaign.">
              <div class="grid gap-5 sm:grid-cols-2">
                <pf-number-field inputId="c-ret" label="Keep data for" suffix="days" [value]="form.retention_days" (valueChange)="set('retention_days', $event)" [error]="e.retention_days" [max]="3650" hint="Counted from the day you archive the campaign." />
                <pf-number-field inputId="c-coach" label="Coach requests per hour" [value]="form.coach_hourly_limit" (valueChange)="set('coach_hourly_limit', $event)" [error]="e.coach_hourly_limit" [max]="1000" hint="Per team. Stops the Pitch Coach being used as a writing service." />
              </div>
              <pf-switch [checked]="form.custom_notice" (checkedChange)="set('custom_notice', $event)" label="Write my own notice" description="Leave this off to use the standard notice, which explains what is collected and how the AI is used." />
              @if (form.custom_notice) {
                <pf-field label="Your notice" [error]="e.data_notice" htmlFor="c-notice">
                  <textarea pfInput id="c-notice" rows="7" [value]="form.data_notice" (input)="set('data_notice', $any($event.target).value)" [invalid]="!!e.data_notice"></textarea>
                </pf-field>
              }
            </pf-panel>
            <pf-card aside>
              <pf-card-header title="What participants will read" [description]="form.custom_notice ? 'Your own text' : 'The standard notice'" />
              <pf-card-body>
                <p class="max-h-[360px] overflow-y-auto text-[13px] leading-relaxed text-fg-muted">
                  {{ form.custom_notice ? form.data_notice || 'Start typing to see your notice here.' : preview() }}
                </p>
              </pf-card-body>
            </pf-card>
          </pf-split>
        }
        @case ('review') {
          <div class="grid gap-5 lg:grid-cols-2">
            <ng-container *ngTemplateOutlet="review; context: { title: 'Details', step: 'details', items: reviewDetails() }" />
            <ng-container *ngTemplateOutlet="review; context: { title: 'Funding rules', step: 'funding', items: reviewFunding() }" />
            <ng-container *ngTemplateOutlet="review; context: { title: 'Scoring', step: 'scoring', items: reviewScoring() }" />
            <ng-container *ngTemplateOutlet="review; context: { title: 'Visibility and privacy', step: 'visibility', items: reviewVisibility() }" />
            <div class="lg:col-span-2">
              <ng-container *ngTemplateOutlet="review; context: { title: 'Data notice and retention', step: 'notice', items: reviewNotice() }" />
            </div>
          </div>
        }
      }

      <ng-template #review let-title="title" let-step="step" let-items="items">
        <pf-card>
          <pf-card-header [title]="title">
            <button actions pfButton size="sm" variant="ghost" (click)="editStep(step)"><svg lucidePencil></svg>Edit<span class="sr-only"> {{ title }}</span></button>
          </pf-card-header>
          <pf-card-body>
            <dl pfKv dense>
              @for (item of items; track item.label) {
                <div pfKvItem [label]="item.label">
                  <span [class]="item.cls ?? ''">{{ item.value }}</span>
                </div>
              }
            </dl>
          </pf-card-body>
        </pf-card>
      </ng-template>

      @if (formError()) {
        <pf-notice tone="danger" title="We could not create the campaign" class="mt-5">{{ formError() }}</pf-notice>
      }

      <div class="mt-6 flex items-center justify-between gap-3 border-t border-line pt-5">
        <button pfButton variant="secondary" (click)="back()"><svg lucideArrowLeft></svg>{{ stepIndex() === 0 ? 'Cancel' : 'Back' }}</button>
        @if (step().key === 'review') {
          <button pfButton [loading]="create.isPending()" (click)="submit()">Create campaign</button>
        } @else {
          <button pfButton (click)="next()">Continue<svg lucideArrowRight class="order-last"></svg></button>
        }
      </div>
    }
  `,
})
export class CampaignWizard {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  private readonly auth = inject(AuthService);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly injector = inject(Injector);
  protected readonly router = inject(Router);

  /** `?from=<id>` opens the "copy a previous campaign" form with that campaign chosen. */
  readonly from = input<string | undefined>();

  protected readonly steps = WIZARD_STEPS;
  protected readonly money = money;
  protected readonly num = num;
  protected readonly date = date;
  protected readonly scoringModes = SCORING_MODES;
  protected readonly fundingVisibility = FUNDING_VISIBILITY;
  protected readonly backerVisibility = BACKER_VISIBILITY;
  protected readonly modeOptions: { value: 'new' | 'clone'; label: string }[] = [
    { value: 'new', label: 'Start from scratch' },
    { value: 'clone', label: 'Copy a previous campaign' },
  ];

  private readonly campaigns = injectCampaigns();
  protected readonly previous = computed(() => this.campaigns.data()?.campaigns ?? []);
  private readonly lecturer = computed(() => this.auth.me.data()?.user.full_name ?? '');

  protected readonly mode = signal<'new' | 'clone'>('new');
  protected readonly cloneFrom = signal('');
  protected readonly cloneTitle = signal('');
  protected readonly cloneError = signal<string | null>(null);

  protected readonly f = signal<WizardForm>(defaultForm());
  protected readonly stepIndex = signal(0);
  protected readonly reached = signal(0);
  protected readonly errors = signal<Errors>({});
  protected readonly formError = signal<string | null>(null);
  protected readonly step = computed(() => WIZARD_STEPS[this.stepIndex()]);

  protected readonly balance = computed(() => Number(this.f().student_opening_balance) || 0);
  protected readonly cap = computed(() => Number(this.f().investment_cap) || 0);
  protected readonly minTeams = computed(() => (this.cap() > 0 ? Math.ceil(this.balance() / this.cap()) : 0));
  protected readonly rubricPercent = computed(() => Math.round(Number(weights(this.f()).rubric) * 100));
  protected readonly preview = computed(() => noticePreview(this.f().title.trim(), this.lecturer(), Number(this.f().retention_days) || 365));

  protected readonly reviewDetails = computed(() => {
    const f = this.f();
    return [
      { label: 'Title', value: f.title || '—' },
      { label: 'Module code', value: f.module_code || 'None' },
      { label: 'Opens', value: f.opens_on || 'Not set' },
      { label: 'Closes', value: f.closes_on || 'Not set' },
      { label: 'Description', value: f.description || 'None' },
    ];
  });
  protected readonly reviewFunding = computed(() => {
    const f = this.f();
    return [
      { label: 'Student balance', value: money(Number(f.student_opening_balance)), cls: 'num' },
      { label: 'Investor balance', value: money(Number(f.investor_opening_balance)), cls: 'num' },
      { label: 'Cap per team', value: money(Number(f.investment_cap)), cls: 'num' },
      { label: 'Teams to back at least', value: f.min_distinct_allocations, cls: 'num' },
      { label: 'Incomplete wallets', value: f.exclude_incomplete_wallets ? 'Left out of scoring' : 'Counted' },
    ];
  });
  protected readonly reviewScoring = computed(() => {
    const f = this.f();
    const w = weights(f);
    return [
      { label: 'Mode', value: labelOf(SCORING_MODES, f.scoring_mode) },
      { label: 'Rubric weight', value: `${Math.round(Number(w.rubric) * 100)}%`, cls: 'num' },
      { label: 'Funding weight', value: `${Math.round(Number(w.funding) * 100)}%`, cls: 'num' },
    ];
  });
  protected readonly reviewVisibility = computed(() => {
    const f = this.f();
    return [
      { label: 'Funding totals', value: labelOf(FUNDING_VISIBILITY, f.funding_visibility) },
      { label: 'Backers visible to', value: labelOf(BACKER_VISIBILITY, f.backer_visibility) },
      { label: 'Teams shown by code', value: f.anonymised_display ? 'Yes' : 'No' },
      { label: 'External investors', value: f.external_investors_enabled ? 'Allowed' : 'Not allowed' },
      { label: 'Ranking after publication', value: f.show_ranking_to_participants ? 'Shown' : 'Hidden' },
    ];
  });
  protected readonly reviewNotice = computed(() => {
    const f = this.f();
    return [
      { label: 'Retention', value: `${f.retention_days} days after archiving`, cls: 'num' },
      { label: 'Coach limit', value: `${f.coach_hourly_limit} requests an hour per team`, cls: 'num' },
      { label: 'Notice', value: f.custom_notice ? f.data_notice : this.preview(), cls: 'text-fg-muted' },
    ];
  });

  protected readonly create = injectMutation(() => ({
    mutationFn: () => this.api.post<CampaignDetail>('/campaigns', toPayload(this.f())),
    onSuccess: async (campaign: CampaignDetail) => {
      await this.qc.invalidateQueries({ queryKey: campaignKeys.list });
      this.toast.success(`${campaign.title} created as a draft.`);
      await this.router.navigateByUrl(campaignHref(campaign.id, 'rubric'));
    },
    onError: (err: Error) => {
      if (err instanceof ApiError && err.field) {
        const key = formKeyOfField(err.field);
        this.errors.set({ [key]: err.message });
        const idx = WIZARD_STEPS.findIndex((s) => s.key === stepOfField(err.field!));
        this.goTo(Math.max(idx, 0));
        this.formError.set(null);
      } else {
        this.formError.set(errorMessage(err));
      }
    },
  }));

  protected readonly clone = injectMutation(() => ({
    mutationFn: () => this.api.post<CloneResult>(`/campaigns/${this.cloneFrom()}/clone`, { title: this.cloneTitle().trim() }),
    onSuccess: async (res: CloneResult) => {
      await this.qc.invalidateQueries({ queryKey: campaignKeys.list });
      this.toast.success(`${res.campaign.title} created from a previous campaign.`);
      await this.router.navigateByUrl(campaignHref(res.campaign.id, 'settings'));
    },
    onError: (err: Error) => this.cloneError.set(errorMessage(err)),
  }));

  constructor() {
    injectCrumbs(() => [{ label: 'Campaigns', href: '/lecturer' }, { label: 'New campaign' }]);
  }

  ngOnInit(): void {
    const from = this.from();
    if (from) {
      this.mode.set('clone');
      this.cloneFrom.set(from);
    }
  }

  protected set<K extends keyof WizardForm>(key: K, value: WizardForm[K]): void {
    this.f.update((prev) => ({ ...prev, [key]: value }));
    if (this.errors()[key]) this.errors.update((prev) => ({ ...prev, [key]: undefined }));
  }

  protected goTo(index: number): void {
    this.stepIndex.set(index);
    this.formError.set(null);
    // People who ask their system for less motion get an instant jump, not an animated scroll.
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.scrollTo({ top: 0, behavior: reduceMotion ? 'auto' : 'smooth' });
    // Screen readers and keyboard users stay where the old step was unless focus moves: put it on
    // the new step's heading (it needs tabindex="-1" to take focus) once the step is on screen.
    afterNextRender(
      () => {
        const heading = this.host.querySelector<HTMLElement>('pf-card-header h2');
        if (!heading) return;
        heading.setAttribute('tabindex', '-1');
        heading.classList.add('focus:outline-none');
        heading.focus({ preventScroll: true });
      },
      { injector: this.injector },
    );
  }

  protected editStep(key: WizardStepKey): void {
    this.goTo(WIZARD_STEPS.findIndex((s) => s.key === key));
  }

  protected next(): void {
    const found = validateStep(this.step().key, this.f());
    this.errors.set(found);
    if (Object.keys(found).length) return;
    const to = Math.min(this.stepIndex() + 1, WIZARD_STEPS.length - 1);
    this.reached.update((r) => Math.max(r, to));
    this.goTo(to);
  }

  protected back(): void {
    if (this.stepIndex() === 0) void this.router.navigateByUrl('/lecturer');
    else this.goTo(this.stepIndex() - 1);
  }

  protected submit(): void {
    this.formError.set(null);
    for (const s of WIZARD_STEPS) {
      const found = validateStep(s.key, this.f());
      if (Object.keys(found).length) {
        this.errors.set(found);
        this.editStep(s.key);
        return;
      }
    }
    this.create.mutate();
  }

  protected submitClone(): void {
    this.cloneError.set(null);
    if (!this.cloneFrom()) return this.cloneError.set('Choose the campaign to copy.');
    if (!this.cloneTitle().trim()) return this.cloneError.set('Give the new campaign a title.');
    this.clone.mutate();
  }

  protected stepTabClass(current: boolean, clickable: boolean): string {
    return cn(
      '-mb-px flex h-10 items-center gap-2 border-b-2 px-2.5 text-[13.5px] font-medium',
      current ? 'border-primary text-fg' : 'border-transparent text-fg-muted',
      clickable && !current && 'hover:text-fg',
      !clickable && 'cursor-default opacity-60',
    );
  }

  protected stepDotClass(current: boolean, done: boolean): string {
    return cn(
      'num inline-flex size-5 items-center justify-center rounded-full border text-[11.5px]',
      current ? 'border-primary bg-primary text-on-fill' : done ? 'border-success-line bg-success-soft text-success' : 'border-line-strong text-fg-subtle',
    );
  }
}
