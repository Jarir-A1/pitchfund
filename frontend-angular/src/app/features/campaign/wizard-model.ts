import { addDays, format } from 'date-fns';
import type { BackerVisibility, CampaignCreate, FundingVisibility, ScoringMode } from '../../core/queries/campaign';
import { fromDateInput } from '../../core/queries/campaign';

/** Everything the wizard collects. Numbers stay as text while typing so a field can be empty. */
export type WizardForm = {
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
  retention_days: string;
  coach_hourly_limit: string;
  custom_notice: boolean;
  data_notice: string;
};

export type WizardStepKey = 'details' | 'funding' | 'scoring' | 'visibility' | 'notice' | 'review';

export const WIZARD_STEPS: { key: WizardStepKey; label: string; hint: string }[] = [
  { key: 'details', label: 'Details', hint: 'Name, dates and a short description' },
  { key: 'funding', label: 'Funding rules', hint: 'Balances, cap and minimum spread' },
  { key: 'scoring', label: 'Scoring', hint: 'How funding affects the grade' },
  { key: 'visibility', label: 'Visibility and privacy', hint: 'Who sees totals and backers' },
  { key: 'notice', label: 'Data notice', hint: 'Retention and the notice students read' },
  { key: 'review', label: 'Review', hint: 'Check everything, then create' },
];

export function defaultForm(): WizardForm {
  const today = new Date();
  return {
    title: '',
    module_code: '',
    description: '',
    opens_on: format(today, 'yyyy-MM-dd'),
    closes_on: format(addDays(today, 28), 'yyyy-MM-dd'),
    student_opening_balance: '1000',
    investor_opening_balance: '2000',
    investment_cap: '500',
    min_distinct_allocations: '3',
    exclude_incomplete_wallets: true,
    scoring_mode: 'graded',
    funding_percent: 10,
    funding_visibility: 'live',
    funding_threshold: '10',
    backer_visibility: 'lecturer_only',
    anonymised_display: false,
    external_investors_enabled: false,
    show_ranking_to_participants: true,
    retention_days: '365',
    coach_hourly_limit: '10',
    custom_notice: false,
    data_notice: '',
  };
}

export type Errors = Partial<Record<keyof WizardForm, string>>;

const MAX_MONEY = 10_000_000;

function intIn(value: string, min: number, max: number, message: string): string | undefined {
  const n = Number(value);
  if (value.trim() === '' || !Number.isInteger(n) || n < min || n > max) return message;
  return undefined;
}

export function validateStep(step: WizardStepKey, f: WizardForm): Errors {
  const e: Errors = {};
  const put = (k: keyof WizardForm, msg: string | undefined) => {
    if (msg) e[k] = msg;
  };
  if (step === 'details') {
    if (!f.title.trim()) e.title = 'Give the campaign a title.';
    else if (f.title.trim().length > 200) e.title = 'Keep the title under 200 characters.';
    if (f.module_code.length > 40) e.module_code = 'Keep the module code under 40 characters.';
    if (f.description.length > 4000) e.description = 'Keep the description under 4,000 characters.';
    if (f.opens_on && f.closes_on && f.closes_on <= f.opens_on) e.closes_on = 'The closing date must be after the opening date.';
  }
  if (step === 'funding') {
    put('student_opening_balance', intIn(f.student_opening_balance, 0, MAX_MONEY, 'Enter a whole number from 0 to 10,000,000.'));
    put('investor_opening_balance', intIn(f.investor_opening_balance, 0, MAX_MONEY, 'Enter a whole number from 0 to 10,000,000.'));
    put('investment_cap', intIn(f.investment_cap, 1, MAX_MONEY, 'Enter a whole number of at least 1.'));
    put('min_distinct_allocations', intIn(f.min_distinct_allocations, 0, 100, 'Enter a whole number from 0 to 100.'));
  }
  if (step === 'visibility' && f.funding_visibility === 'hidden_until_threshold') {
    put('funding_threshold', intIn(f.funding_threshold, 0, 100_000, 'Enter a whole number from 0 to 100,000.'));
  }
  if (step === 'notice') {
    put('retention_days', intIn(f.retention_days, 30, 3650, 'Keep data for between 30 and 3,650 days.'));
    put('coach_hourly_limit', intIn(f.coach_hourly_limit, 1, 1000, 'Enter a limit from 1 to 1,000 requests an hour.'));
    if (f.custom_notice && f.data_notice.length > 5000) e.data_notice = 'Keep the notice under 5,000 characters.';
    if (f.custom_notice && !f.data_notice.trim()) e.data_notice = 'Write your notice, or switch back to the standard one.';
  }
  return e;
}

/** Which step shows a field, so a server error can send the person back to it. */
export function stepOfField(field: string): WizardStepKey {
  if (['title', 'module_code', 'description', 'opens_at', 'closes_at'].includes(field)) return 'details';
  if (['student_opening_balance', 'investor_opening_balance', 'investment_cap', 'min_distinct_allocations', 'exclude_incomplete_wallets'].includes(field)) return 'funding';
  if (['scoring_mode', 'rubric_weight', 'funding_weight'].includes(field)) return 'scoring';
  if (['funding_visibility', 'funding_threshold', 'backer_visibility', 'anonymised_display', 'external_investors_enabled', 'show_ranking_to_participants'].includes(field)) return 'visibility';
  if (['retention_days', 'coach_hourly_limit', 'data_notice'].includes(field)) return 'notice';
  return 'details';
}

/** The server names fields differently from the form in a few places. */
export function formKeyOfField(field: string): keyof WizardForm {
  const map: Record<string, keyof WizardForm> = {
    opens_at: 'opens_on',
    closes_at: 'closes_on',
    funding_weight: 'funding_percent',
    rubric_weight: 'funding_percent',
  };
  return (map[field] ?? field) as keyof WizardForm;
}

export function weights(f: Pick<WizardForm, 'scoring_mode' | 'funding_percent'>): { rubric: string; funding: string } {
  const funding = f.scoring_mode === 'separate_prize' ? 0 : f.funding_percent;
  return { rubric: ((100 - funding) / 100).toFixed(3), funding: (funding / 100).toFixed(3) };
}

export function toPayload(f: WizardForm): CampaignCreate {
  const w = weights(f);
  return {
    title: f.title.trim(),
    module_code: f.module_code.trim() || null,
    description: f.description.trim(),
    opens_at: fromDateInput(f.opens_on),
    closes_at: fromDateInput(f.closes_on),
    student_opening_balance: Number(f.student_opening_balance),
    investor_opening_balance: Number(f.investor_opening_balance),
    investment_cap: Number(f.investment_cap),
    min_distinct_allocations: Number(f.min_distinct_allocations),
    exclude_incomplete_wallets: f.exclude_incomplete_wallets,
    scoring_mode: f.scoring_mode,
    rubric_weight: w.rubric,
    funding_weight: w.funding,
    funding_visibility: f.funding_visibility,
    funding_threshold: Number(f.funding_threshold) || 0,
    backer_visibility: f.backer_visibility,
    anonymised_display: f.anonymised_display,
    external_investors_enabled: f.external_investors_enabled,
    show_ranking_to_participants: f.show_ranking_to_participants,
    coach_hourly_limit: Number(f.coach_hourly_limit),
    retention_days: Number(f.retention_days),
    data_notice: f.custom_notice ? f.data_notice.trim() : null,
  };
}
