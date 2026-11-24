import { ChangeDetectionStrategy, Component, computed, inject, input, linkedSignal, signal, untracked } from '@angular/core';
import { injectMutation } from '@tanstack/angular-query';
import { LucideLock } from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../core/api';
import {
  BACKER_VISIBILITY,
  FUNDING_VISIBILITY,
  SCORING_MODES,
  fromDateInput,
  injectRefreshCampaign,
  toDateInput,
  type BackerVisibility,
  type CampaignDetail,
  type CampaignUpdate,
  type FundingVisibility,
  type ScoringMode,
} from '../../core/queries/campaign';
import { ToastService } from '../../core/toast';
import { Button } from '../../ui/button';
import { Card, CardBody, CardFooter } from '../../ui/card';
import { ConfirmService } from '../../ui/dialog';
import { Notice } from '../../ui/feedback';
import { Field, Input, Switch } from '../../ui/field';
import { Group } from './common';
import { ChoiceList, NumberField } from './form-bits';

type Form = {
  title: string;
  module_code: string;
  description: string;
  opens_on: string;
  closes_on: string;
  student_opening_balance: string;
  investor_opening_balance: string;
  investment_cap: string;
  min_distinct_allocations: string;
  exclude_incomplete_wallets: boolean;
  scoring_mode: ScoringMode;
  funding_percent: number;
  funding_visibility: FundingVisibility;
  funding_threshold: string;
  backer_visibility: BackerVisibility;
  anonymised_display: boolean;
  external_investors_enabled: boolean;
  show_ranking_to_participants: boolean;
  coach_hourly_limit: string;
  retention_days: string;
  data_notice: string;
};

type UpdateResult = { campaign: CampaignDetail; changes: Record<string, unknown[]>; wallets_updated: number; warnings?: string[] };

const LABELS: Record<string, string> = {
  title: 'Title',
  module_code: 'Module code',
  description: 'Description',
  opens_at: 'Opening date',
  closes_at: 'Closing date',
  student_opening_balance: 'Student balance',
  investor_opening_balance: 'Investor balance',
  investment_cap: 'Cap per team',
  min_distinct_allocations: 'Teams to back at least',
  exclude_incomplete_wallets: 'Incomplete wallets',
  scoring_mode: 'Scoring mode',
  rubric_weight: 'Rubric weight',
  funding_weight: 'Funding weight',
  funding_visibility: 'Funding totals',
  funding_threshold: 'Investment threshold',
  backer_visibility: 'Backer visibility',
  anonymised_display: 'Teams shown by code',
  external_investors_enabled: 'External investors',
  show_ranking_to_participants: 'Ranking after publication',
  coach_hourly_limit: 'Coach limit',
  retention_days: 'Retention',
  data_notice: 'Data notice',
};

function fromCampaign(c: CampaignDetail): Form {
  return {
    title: c.title,
    module_code: c.module_code ?? '',
    description: c.description,
    opens_on: toDateInput(c.opens_at),
    closes_on: toDateInput(c.closes_at),
    student_opening_balance: String(c.student_opening_balance),
    investor_opening_balance: String(c.investor_opening_balance),
    investment_cap: String(c.investment_cap),
    min_distinct_allocations: String(c.min_distinct_allocations),
    exclude_incomplete_wallets: c.exclude_incomplete_wallets,
    scoring_mode: c.scoring_mode,
    // A graded campaign shows its real weight, even 0%. A separate prize stores 0 by design, so the slider starts at the usual 10%.
    funding_percent: c.scoring_mode === 'graded' ? Math.round(c.funding_weight * 100) : 10,
    funding_visibility: c.funding_visibility,
    funding_threshold: String(c.manage?.funding_threshold ?? 10),
    backer_visibility: c.backer_visibility,
    anonymised_display: c.anonymised_display,
    external_investors_enabled: c.external_investors_enabled,
    show_ranking_to_participants: c.manage?.show_ranking_to_participants ?? true,
    coach_hourly_limit: String(c.manage?.coach_hourly_limit ?? 10),
    retention_days: String(c.retention_days),
    data_notice: c.data_notice,
  };
}

/** Server field name -> form field name, so an API error lands under the right control. */
const FORM_KEY: Record<string, keyof Form> = {
  opens_at: 'opens_on',
  closes_at: 'closes_on',
  funding_weight: 'funding_percent',
  rubric_weight: 'funding_percent',
};

@Component({
  selector: 'pf-settings-tab',
  imports: [Button, Card, CardBody, CardFooter, Notice, Field, Input, Switch, Group, ChoiceList, NumberField],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let form = f();
    @let e = errors();
    <pf-card>
      <pf-card-body class="space-y-0">
        @if (readOnly()) {
          <pf-notice tone="info" title="This campaign is archived" class="mb-5">Archived campaigns are a read-only record, so settings cannot be changed.</pf-notice>
        }
        @if (!readOnly() && !draft()) {
          <pf-notice tone="info" class="mb-5" title="Changes need a reason">
            This campaign has left draft. When you save, you will be asked why. The reason, the old value and the new value go into the audit trail.
          </pf-notice>
        }

        <pf-group title="Details" description="What students and investors see at the top of the campaign.">
          <pf-field label="Title" required [error]="e.title" htmlFor="s-title">
            <input pfInput id="s-title" [value]="form.title" (input)="set('title', $any($event.target).value)" [invalid]="!!e.title" [disabled]="readOnly()" />
          </pf-field>
          <pf-field label="Module code" htmlFor="s-code" [error]="e.module_code">
            <input pfInput id="s-code" class="max-w-[220px]" [value]="form.module_code" (input)="set('module_code', $any($event.target).value)" [disabled]="readOnly()" />
          </pf-field>
          <pf-field label="Description" htmlFor="s-desc" [error]="e.description">
            <textarea pfInput id="s-desc" rows="4" [value]="form.description" (input)="set('description', $any($event.target).value)" [disabled]="readOnly()"></textarea>
          </pf-field>
          <div class="grid gap-4 sm:grid-cols-2">
            <pf-field label="Opens" htmlFor="s-open" [error]="e.opens_on">
              <input pfInput id="s-open" type="date" [value]="form.opens_on" (input)="set('opens_on', $any($event.target).value)" [disabled]="readOnly()" />
            </pf-field>
            <pf-field label="Closes" htmlFor="s-close" [error]="e.closes_on" hint="The planned deadline. You still close the campaign yourself.">
              <input pfInput id="s-close" type="date" [value]="form.closes_on" (input)="set('closes_on', $any($event.target).value)" [disabled]="readOnly()" [invalid]="!!e.closes_on" />
            </pf-field>
          </div>
        </pf-group>

        <pf-group title="Funding rules" description="Every wallet plays by the same rules, so these are fixed once the investment window opens.">
          @if (moneyLock(); as lock) {
            <pf-notice tone="warning" [icon]="lockIcon" title="Money rules are locked">{{ lock.reason }}</pf-notice>
          }
          <div class="grid gap-5 sm:grid-cols-2">
            <pf-number-field inputId="s-sb" label="Student balance" prefix="V$" [value]="form.student_opening_balance" (valueChange)="set('student_opening_balance', $event)" [error]="e.student_opening_balance" [disabled]="isLocked('student_opening_balance')" />
            <pf-number-field inputId="s-ib" label="Investor balance" prefix="V$" [value]="form.investor_opening_balance" (valueChange)="set('investor_opening_balance', $event)" [error]="e.investor_opening_balance" [disabled]="isLocked('investor_opening_balance')" />
            <pf-number-field inputId="s-cap" label="Cap per team" prefix="V$" [value]="form.investment_cap" (valueChange)="set('investment_cap', $event)" [error]="e.investment_cap" [disabled]="isLocked('investment_cap')" hint="The most one person can put into one team." />
            <pf-number-field inputId="s-min" label="Teams to back at least" [value]="form.min_distinct_allocations" (valueChange)="set('min_distinct_allocations', $event)" [error]="e.min_distinct_allocations" [disabled]="isLocked('min_distinct_allocations')" [max]="100" />
          </div>
          <pf-switch
            [checked]="form.exclude_incomplete_wallets"
            (checkedChange)="set('exclude_incomplete_wallets', $event)"
            [disabled]="isLocked('exclude_incomplete_wallets')"
            label="Leave out incomplete wallets"
            description="Money from wallets that did not back enough teams does not count towards scoring."
          />
        </pf-group>

        <pf-group title="Scoring" description="How funding counts towards the final score.">
          <pf-choice-list label="Scoring mode" [value]="form.scoring_mode" (valueChange)="set('scoring_mode', $event)" [options]="scoringModes" [disabled]="isLocked('scoring_mode')" />
          @if (form.scoring_mode === 'graded') {
            <div class="space-y-2 rounded-[var(--r)] border border-line bg-surface-2 p-4">
              <div class="flex items-baseline justify-between gap-3">
                <label for="s-fw" class="text-[13px] font-medium">Funding weight</label>
                <span class="num text-[13px] text-fg-muted">Rubric {{ 100 - form.funding_percent }}% · Funding {{ form.funding_percent }}%</span>
              </div>
              <input
                id="s-fw"
                type="range"
                min="0"
                max="50"
                step="5"
                [value]="form.funding_percent"
                [disabled]="isLocked('funding_weight')"
                (input)="set('funding_percent', +$any($event.target).value)"
                class="w-full"
                style="accent-color: var(--primary)"
              />
              @if (e.funding_percent) {
                <p class="text-[12.5px] font-medium text-danger" role="alert">{{ e.funding_percent }}</p>
              }
            </div>
          }
          @if (weightNote() || (form.scoring_mode === 'graded' && form.funding_percent > 10)) {
            <pf-notice tone="warning" title="Above the usual range">
              {{
                weightNote() ??
                  'In the project survey, 56.0% of students wanted funding kept outside the grade, and 4 of 7 lecturers chose a funding weight of 10% or less. Separate prize mode keeps funding out of the grade.'
              }}
            </pf-notice>
          }
        </pf-group>

        <pf-group title="Visibility and privacy" description="Who can see funding totals and backers.">
          <div class="space-y-2">
            <div class="text-[13px] font-medium">Funding totals</div>
            <pf-choice-list label="Funding totals" [value]="form.funding_visibility" (valueChange)="set('funding_visibility', $event)" [options]="fundingVisibility" [disabled]="isLocked('funding_visibility')" />
            @if (form.funding_visibility === 'hidden_until_threshold') {
              <pf-number-field inputId="s-thr" label="Investments before totals show" [value]="form.funding_threshold" (valueChange)="set('funding_threshold', $event)" [error]="e.funding_threshold" [disabled]="isLocked('funding_threshold')" [max]="100000" />
            }
          </div>
          <div class="space-y-2">
            <div class="text-[13px] font-medium">Who can see backers</div>
            <pf-choice-list label="Backer visibility" [value]="form.backer_visibility" (valueChange)="set('backer_visibility', $event)" [options]="backerVisibility" [disabled]="isLocked('backer_visibility')" />
          </div>
          <div class="space-y-4 border-t border-line pt-4">
            <pf-switch [checked]="form.anonymised_display" (checkedChange)="set('anonymised_display', $event)" [disabled]="isLocked('anonymised_display')" label="Show teams by code" description="Pitch cards show Team T04 instead of names and members." />
            <pf-switch [checked]="form.external_investors_enabled" (checkedChange)="set('external_investors_enabled', $event)" [disabled]="isLocked('external_investors_enabled')" label="Allow external investors" description="Lets you invite alumni and industry guests on the Investors tab." />
            <pf-switch [checked]="form.show_ranking_to_participants" (checkedChange)="set('show_ranking_to_participants', $event)" [disabled]="isLocked('show_ranking_to_participants')" label="Show the ranking after publication" description="Students see where their team placed once you publish." />
          </div>
        </pf-group>

        <pf-group title="Coach and data" description="Limits on the Pitch Coach and how long data is kept.">
          <div class="grid gap-5 sm:grid-cols-2">
            <pf-number-field inputId="s-coach" label="Coach requests per hour" [value]="form.coach_hourly_limit" (valueChange)="set('coach_hourly_limit', $event)" [error]="e.coach_hourly_limit" [disabled]="isLocked('coach_hourly_limit')" [max]="1000" hint="Per team." />
            <pf-number-field inputId="s-ret" label="Keep data for" suffix="days" [value]="form.retention_days" (valueChange)="set('retention_days', $event)" [error]="e.retention_days" [disabled]="isLocked('retention_days')" [max]="3650" hint="Counted from the day you archive." />
          </div>
          <pf-field label="Data notice" htmlFor="s-notice" [error]="e.data_notice" hint="Participants accept this notice. If you change it, everyone is asked to accept it again.">
            <textarea pfInput id="s-notice" rows="7" [value]="form.data_notice" (input)="set('data_notice', $any($event.target).value)" [disabled]="isLocked('data_notice')"></textarea>
          </pf-field>
        </pf-group>
      </pf-card-body>
      @if (!readOnly()) {
        <pf-card-footer class="sticky bottom-0 justify-between">
          <span class="text-[13px] text-fg-muted" aria-live="polite">
            {{ dirty() ? changedKeys().length + ' unsaved ' + (changedKeys().length === 1 ? 'change' : 'changes') : 'No changes yet' }}
          </span>
          <div class="flex items-center gap-2">
            @if (formError()) {
              <span class="text-[12.5px] font-medium text-danger" role="alert">{{ formError() }}</span>
            }
            <button pfButton variant="ghost" [disabled]="!dirty() || save.isPending()" (click)="discard()">Discard</button>
            <button pfButton (click)="submit()" [loading]="save.isPending()" [disabled]="!dirty()">Save changes</button>
          </div>
        </pf-card-footer>
      }
    </pf-card>
  `,
})
export class SettingsTab {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  readonly campaign = input.required<CampaignDetail>();
  protected readonly lockIcon = LucideLock;
  protected readonly scoringModes = SCORING_MODES;
  protected readonly fundingVisibility = FUNDING_VISIBILITY;
  protected readonly backerVisibility = BACKER_VISIBILITY;
  private readonly refresh = injectRefreshCampaign(() => this.campaign().id);

  /** The saved settings. A new version (a save here, or another tab or device) resets the form. */
  private readonly versionKey = computed(() => {
    const c = this.campaign();
    return `${c.id}-${c.settings_version}-${c.status}`;
  });
  private readonly base = computed<Form>(() => {
    this.versionKey();
    return untracked(() => fromCampaign(this.campaign()));
  });
  protected readonly f = linkedSignal<Form>(() => this.base());
  protected readonly errors = linkedSignal<Partial<Record<keyof Form, string>>>(() => {
    this.base();
    return {};
  });
  protected readonly formError = linkedSignal<string | null>(() => {
    this.base();
    return null;
  });

  protected readonly draft = computed(() => this.campaign().status === 'draft');
  protected readonly readOnly = computed(() => this.campaign().status === 'archived' || !this.campaign().manage);
  protected readonly moneyLock = computed(() => (this.campaign().manage?.locks ?? []).find((l) => l.fields.includes('investment_cap')) ?? null);
  protected readonly weightNote = computed(() => this.campaign().manage?.funding_weight_note ?? null);

  /** Only what changed, in the shape of the PATCH body. */
  protected readonly patch = computed<CampaignUpdate>(() => {
    const f = this.f();
    const base = this.base();
    const patch: CampaignUpdate = {};
    if (f.title.trim() !== base.title) patch.title = f.title.trim();
    if (f.module_code.trim() !== base.module_code) patch.module_code = f.module_code.trim() || null;
    if (f.description.trim() !== base.description) patch.description = f.description.trim();
    if (f.opens_on !== base.opens_on) patch.opens_at = fromDateInput(f.opens_on);
    if (f.closes_on !== base.closes_on) patch.closes_at = fromDateInput(f.closes_on);
    const numeric = [
      'student_opening_balance',
      'investor_opening_balance',
      'investment_cap',
      'min_distinct_allocations',
      'funding_threshold',
      'coach_hourly_limit',
      'retention_days',
    ] as const;
    for (const k of numeric) if (f[k] !== base[k] && f[k] !== '') (patch as Record<string, unknown>)[k] = Number(f[k]);
    const flags = ['exclude_incomplete_wallets', 'anonymised_display', 'external_investors_enabled', 'show_ranking_to_participants'] as const;
    for (const k of flags) if (f[k] !== base[k]) patch[k] = f[k];
    if (f.funding_visibility !== base.funding_visibility) patch.funding_visibility = f.funding_visibility;
    if (f.backer_visibility !== base.backer_visibility) patch.backer_visibility = f.backer_visibility;
    if (f.data_notice.trim() !== base.data_notice) patch.data_notice = f.data_notice.trim();

    if (f.scoring_mode !== base.scoring_mode) {
      patch.scoring_mode = f.scoring_mode;
      const funding = f.scoring_mode === 'separate_prize' ? 0 : f.funding_percent;
      patch.funding_weight = (funding / 100).toFixed(3);
      patch.rubric_weight = ((100 - funding) / 100).toFixed(3);
    } else if (f.scoring_mode === 'graded' && f.funding_percent !== base.funding_percent) {
      patch.funding_weight = (f.funding_percent / 100).toFixed(3);
      patch.rubric_weight = ((100 - f.funding_percent) / 100).toFixed(3);
    }
    return patch;
  });
  protected readonly changedKeys = computed(() => Object.keys(this.patch()));
  protected readonly dirty = computed(() => this.changedKeys().length > 0);

  protected readonly save = injectMutation(() => ({
    mutationFn: (reason?: string) =>
      this.api.patch<UpdateResult>(`/campaigns/${this.campaign().id}`, { ...this.patch(), ...(reason ? { reason } : {}) }),
    onSuccess: async (res: UpdateResult) => {
      await this.refresh();
      this.toast.success('Settings saved.');
      if (res.wallets_updated) this.toast.message(`${res.wallets_updated} ${res.wallets_updated === 1 ? 'wallet was' : 'wallets were'} updated to match.`);
      for (const w of res.warnings ?? []) this.toast.message(w);
    },
    onError: (err: Error) => {
      if (err instanceof ApiError && err.field) {
        const key = FORM_KEY[err.field] ?? (err.field as keyof Form);
        this.errors.set({ [key]: err.message });
        this.formError.set(null);
      } else {
        this.formError.set(errorMessage(err));
      }
    },
  }));

  protected isLocked(key: string): boolean {
    return this.readOnly() || (this.campaign().manage?.locked_fields ?? []).includes(key);
  }

  protected set<K extends keyof Form>(key: K, value: Form[K]): void {
    this.f.update((p) => ({ ...p, [key]: value }));
    this.errors.update((p) => ({ ...p, [key]: undefined }));
    this.formError.set(null);
  }

  protected discard(): void {
    this.f.set(this.base());
    this.errors.set({});
    this.formError.set(null);
  }

  private validate(): boolean {
    const f = this.f();
    const e: Partial<Record<keyof Form, string>> = {};
    if (!f.title.trim()) e.title = 'Give the campaign a title.';
    const range = (k: keyof Form, lo: number, hi: number, msg: string) => {
      const n = Number(f[k]);
      if (String(f[k]).trim() === '' || !Number.isInteger(n) || n < lo || n > hi) e[k] = msg;
    };
    range('student_opening_balance', 0, 10_000_000, 'Enter a whole number from 0 to 10,000,000.');
    range('investor_opening_balance', 0, 10_000_000, 'Enter a whole number from 0 to 10,000,000.');
    range('investment_cap', 1, 10_000_000, 'Enter a whole number of at least 1.');
    range('min_distinct_allocations', 0, 100, 'Enter a whole number from 0 to 100.');
    range('coach_hourly_limit', 1, 1000, 'Enter a limit from 1 to 1,000.');
    range('retention_days', 30, 3650, 'Keep data for between 30 and 3,650 days.');
    if (f.funding_visibility === 'hidden_until_threshold') range('funding_threshold', 0, 100000, 'Enter a whole number from 0 to 100,000.');
    if (f.opens_on && f.closes_on && f.closes_on <= f.opens_on) e.closes_on = 'The closing date must be after the opening date.';
    this.errors.set(e);
    return Object.keys(e).length === 0;
  }

  protected async submit(): Promise<void> {
    if (!this.dirty() || !this.validate()) return;
    let reason: string | undefined;
    if (this.campaign().manage?.reason_required && !this.draft()) {
      const changed = this.changedKeys()
        .map((k) => LABELS[k] ?? k)
        .filter((v, i, a) => a.indexOf(v) === i)
        .join(', ');
      const res = await this.confirm.ask({
        title: 'Save these changes?',
        message: [
          `You are changing: ${changed}.`,
          'Participants are told about changes that affect them. Every change is saved in the audit trail with your reason.',
        ],
        confirmLabel: 'Save changes',
        requireReason: { label: 'Reason for the change', placeholder: 'For example: extended the deadline after the public holiday' },
      });
      if (!res.confirmed) return;
      reason = res.reason;
    }
    this.save.mutate(reason);
  }
}
