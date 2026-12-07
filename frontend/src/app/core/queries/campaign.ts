import { inject } from '@angular/core';
import { QueryClient, injectInfiniteQuery, injectQuery } from '@tanstack/angular-query';
import { Api } from '../api';
import type { components } from '../api-types';

type S = components['schemas'];

export type CampaignList = S['CampaignList'];
export type CampaignListItem = S['CampaignListItem'];
export type CampaignDetail = S['CampaignDetail'];
export type CampaignCreate = S['CampaignCreate'];
export type CampaignUpdate = S['CampaignUpdate'];
export type CampaignStatus = S['CampaignStatus'];
export type ScoringMode = S['ScoringMode'];
export type FundingVisibility = S['FundingVisibility'];
export type BackerVisibility = S['BackerVisibility'];
export type TransitionOption = S['TransitionOption'];
export type CampaignOverview = S['CampaignOverview'];
export type CampaignDeletionPreview = S['CampaignDeletionPreview'];
export type CampaignDeleted = S['CampaignDeleted'];
export type TeamList = S['TeamList'];
export type TeamRow = S['TeamRow'];
export type InvestorList = S['InvestorList'];
export type InvestorRow = S['InvestorRow'];
export type RubricView = S['RubricView'];
export type RubricOut = S['RubricOut'];
export type CriterionOut = S['CriterionOut'];
export type LevelBand = S['LevelBand'];
export type BriefView = S['BriefView'];
export type IntegrityReport = S['IntegrityReport'];
export type AuditPage = S['AuditPage'];
export type AuditEntry = S['AuditEntryOut'];

/** Query keys. Everything for one campaign sits under ["campaign", id] so live events refresh it all. */
export const campaignKeys = {
  list: ['campaigns'] as const,
  detail: (id: string) => ['campaign', id] as const,
  overview: (id: string) => ['campaign', id, 'overview'] as const,
  teams: (id: string) => ['campaign', id, 'teams'] as const,
  investors: (id: string) => ['campaign', id, 'investors'] as const,
  rubric: (id: string) => ['campaign', id, 'rubric'] as const,
  brief: (id: string) => ['campaign', id, 'brief'] as const,
  integrity: (id: string) => ['campaign', id, 'integrity'] as const,
  audit: (id: string, action: string) => ['campaign', id, 'audit', action] as const,
};

type Id = () => string;
type On = () => boolean;
const always: On = () => true;

export function injectCampaigns() {
  const api = inject(Api);
  return injectQuery(() => ({ queryKey: campaignKeys.list, queryFn: () => api.get<CampaignList>('/campaigns') }));
}

export function injectCampaign(id: Id) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: campaignKeys.detail(id()),
    queryFn: () => api.get<CampaignDetail>(`/campaigns/${id()}`),
    enabled: !!id(),
  }));
}

export function injectOverview(id: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: campaignKeys.overview(id()),
    queryFn: () => api.get<CampaignOverview>(`/campaigns/${id()}/overview`),
    enabled: !!id() && enabled(),
  }));
}

export function injectTeams(id: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: campaignKeys.teams(id()),
    queryFn: () => api.get<TeamList>(`/campaigns/${id()}/teams`),
    enabled: !!id() && enabled(),
  }));
}

export function injectInvestors(id: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: campaignKeys.investors(id()),
    queryFn: () => api.get<InvestorList>(`/campaigns/${id()}/investors`),
    enabled: !!id() && enabled(),
  }));
}

export function injectRubric(id: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: campaignKeys.rubric(id()),
    queryFn: () => api.get<RubricView>(`/campaigns/${id()}/rubric`),
    enabled: !!id() && enabled(),
  }));
}

export function injectBrief(id: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: campaignKeys.brief(id()),
    queryFn: () => api.get<BriefView>(`/campaigns/${id()}/brief`),
    enabled: !!id() && enabled(),
  }));
}

export function injectIntegrity(id: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: campaignKeys.integrity(id()),
    queryFn: () => api.get<IntegrityReport>(`/campaigns/${id()}/integrity`),
    enabled: !!id() && enabled(),
  }));
}

export function injectAuditLog(id: Id, action: () => string) {
  const api = inject(Api);
  return injectInfiniteQuery(() => ({
    queryKey: campaignKeys.audit(id(), action()),
    queryFn: ({ pageParam }: { pageParam: number | null }) =>
      api.get<AuditPage>(`/campaigns/${id()}/audit`, { action: action() || undefined, limit: 25, before_id: pageParam ?? undefined }),
    initialPageParam: null as number | null,
    getNextPageParam: (last: AuditPage) => (last.has_more ? (last.next_before_id ?? undefined) : undefined),
    enabled: !!id(),
  }));
}

/** Refresh everything about a campaign (and the lists that show it) after a change. */
export function injectRefreshCampaign(id: Id): () => Promise<void> {
  const qc = inject(QueryClient);
  return async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: campaignKeys.detail(id()) }),
      qc.invalidateQueries({ queryKey: campaignKeys.list }),
      qc.invalidateQueries({ queryKey: ['me'] }),
    ]);
  };
}

/* ----------------------------------------------------------------------------- labels */

export const LIFECYCLE: { key: CampaignStatus; label: string }[] = [
  { key: 'draft', label: 'Draft' },
  { key: 'open', label: 'Open' },
  { key: 'funding', label: 'Funding' },
  { key: 'locked', label: 'Locked' },
  { key: 'review', label: 'Review' },
  { key: 'published', label: 'Published' },
];

export const FUNDING_VISIBILITY: { value: FundingVisibility; label: string; hint: string }[] = [
  { value: 'live', label: 'Live totals', hint: 'Everyone sees how much each team has raised as it happens.' },
  {
    value: 'hidden_until_threshold',
    label: 'Hidden until a threshold',
    hint: 'Totals stay hidden until enough investments have been placed, so early backers are not copied.',
  },
  { value: 'revealed_at_close', label: 'Revealed at close', hint: 'Totals stay hidden while funding is open and appear when it closes.' },
  { value: 'lecturer_only', label: 'Lecturer only', hint: 'Only you see funding totals. Students and investors never do.' },
];

export const BACKER_VISIBILITY: { value: BackerVisibility; label: string; hint: string }[] = [
  { value: 'lecturer_only', label: 'Lecturer only', hint: 'Only you can see who backed which team.' },
  { value: 'team', label: 'The backed team', hint: 'A team can see who backed it.' },
  { value: 'everyone', label: 'Everyone', hint: 'Backer names show on pitch pages.' },
];

export const SCORING_MODES: { value: ScoringMode; label: string; hint: string }[] = [
  { value: 'graded', label: 'Graded', hint: 'Funding counts for a small share of the final score.' },
  { value: 'separate_prize', label: 'Separate prize', hint: 'Funding never touches the grade. The most-funded team wins its own prize.' },
];

export function labelOf<T extends string>(list: { value: T; label: string }[], value: T | null | undefined): string {
  return list.find((o) => o.value === value)?.label ?? String(value ?? '—');
}

/** Turn a stored date-time into the value of a date input (local day). */
export function toDateInput(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** A date input value becomes 09:00 local time on that day, sent as UTC. */
export function fromDateInput(value: string): string | null {
  if (!value) return null;
  const d = new Date(`${value}T09:00:00`);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

export function noticePreview(title: string, lecturer: string, days: number): string {
  return (
    'What is collected: your name, university email address, team membership, uploaded proposal, slides and video link, ' +
    'Pitch Coach requests, investments and, after the campaign, rubric scores. ' +
    `Purpose: to run the ${title || 'campaign'} pitch assignment. ` +
    'Use of AI: your text is sent only to the AI model providers configured by the university, only to produce hints and scores, ' +
    'and it is never used to train or fine-tune any model. ' +
    `Retention: the data is kept for ${days} days after the campaign is archived and is then deleted automatically. ` +
    `Your rights: you may ask ${lecturer || 'your lecturer'} to see or correct your data.`
  );
}
