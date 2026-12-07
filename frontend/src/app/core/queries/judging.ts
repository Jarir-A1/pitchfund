import { inject } from '@angular/core';
import { QueryClient, injectMutation, injectQuery } from '@tanstack/angular-query';
import { Api, errorMessage } from '../api';
import type { components } from '../api-types';
import { ToastService } from '../toast';

type S = components['schemas'];
export type CampaignDetail = S['CampaignDetail'];
export type JudgingOverview = S['JudgingOverview'];
export type JudgeRun = S['JudgeRunOut'];
export type ProposalRow = S['ProposalRow'];
export type Scorecard = S['Scorecard'];
export type ScorecardCriterion = S['ScorecardCriterion'];
export type OverrideRequest = S['OverrideRequest'];
export type AwardsOut = S['AwardsOut'];
export type ResultsOut = S['ResultsOut'];
export type AwardLabel = NonNullable<ProposalRow['final_award']>;
export type EvaluationSummary = S['EvaluationSummary'];
export type StudyStarted = S['StudyStarted'];
export type StudyStopped = S['StudyStopped'];
export type CitationSample = S['CitationSample'];
export type CitationSampleItem = S['CitationSampleItem'];
export type CitationVerdict = NonNullable<CitationSampleItem['verdict']>;
export type BlindMarking = S['BlindMarking'];
export type IntegrityReport = S['IntegrityReport'];

/** Campaign states in which the Judge page is still locked. */
export const PRE_JUDGING = ['draft', 'open', 'funding'];

type Id = () => string;
type On = () => boolean;
const always: On = () => true;

export function injectJudging(id: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['judging', id()],
    queryFn: () => api.get<JudgingOverview>(`/campaigns/${id()}/judging`),
    enabled: !!id() && enabled(),
    // Live events refresh this; polling is only a fallback while a run is active.
    refetchInterval: (q: { state: { data?: JudgingOverview } }) => (q.state.data?.runs.some((r) => r.is_active) ? 5000 : false),
  }));
}

export function injectIntegrityCount(id: Id, enabled: On) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['integrity', id()],
    queryFn: () => api.get<IntegrityReport>(`/campaigns/${id()}/integrity`),
    enabled: !!id() && enabled(),
  }));
}

export function injectPublishedResults(id: Id, enabled: On) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['results', id()],
    queryFn: () => api.get<ResultsOut>(`/campaigns/${id()}/results`),
    enabled: !!id() && enabled(),
  }));
}

export function injectScorecard(id: Id, teamId: Id) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['judging', id(), 'scorecard', teamId()],
    queryFn: () => api.get<Scorecard>(`/campaigns/${id()}/judging/teams/${teamId()}`),
    enabled: !!id() && !!teamId(),
  }));
}

export function injectEvaluation(id: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['evaluation', id()],
    queryFn: () => api.get<EvaluationSummary>(`/campaigns/${id()}/evaluation`),
    enabled: !!id() && enabled(),
    refetchInterval: (q: { state: { data?: EvaluationSummary } }) => (q.state.data?.running.length ? 5000 : false),
  }));
}

export function injectBlindMarking(id: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['evaluation', id(), 'blind'],
    queryFn: () => api.get<BlindMarking>(`/campaigns/${id()}/evaluation/blind-marking`),
    enabled: !!id() && enabled(),
  }));
}

export function injectCitationSample(id: Id, enabled: On, size: () => number = () => 50) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['evaluation', id(), 'citations', size()],
    queryFn: () => api.get<CitationSample>(`/campaigns/${id()}/evaluation/citation-sample`, { size: size() }),
    enabled: !!id() && enabled(),
  }));
}

/** A mutation that toasts the server's message on failure and refreshes the judging caches. */
export function injectJudgingMutation<TVars, TData>(
  cid: Id,
  fn: (api: Api, vars: TVars) => Promise<TData>,
  opts: { success?: string | ((d: TData) => string); also?: () => unknown[][] } = {},
) {
  const api = inject(Api);
  const qc = inject(QueryClient);
  const toast = inject(ToastService);
  return injectMutation(() => ({
    mutationFn: (vars: TVars) => fn(api, vars),
    onSuccess: (data: TData) => {
      const id = cid();
      for (const queryKey of [['judging', id], ['evaluation', id], ['campaign', id], ['results', id], ...(opts.also?.() ?? [])]) {
        void qc.invalidateQueries({ queryKey });
      }
      if (opts.success) toast.success(typeof opts.success === 'function' ? opts.success(data) : opts.success);
    },
    onError: (err: Error) => toast.error(errorMessage(err)),
  }));
}

export const judgingApi = {
  startRun: (api: Api, cid: string) => api.post<JudgeRun>(`/campaigns/${cid}/judging/runs`),
  retryRun: (api: Api, runId: string) => api.post<JudgeRun>(`/judge-runs/${runId}/retry`),
  cancelRun: (api: Api, runId: string) => api.post<JudgeRun>(`/judge-runs/${runId}/cancel`),
  setAward: (api: Api, cid: string, teamId: string, body: { final_award: AwardLabel | null; adjustment_note: string | null }) =>
    api.put<AwardsOut>(`/campaigns/${cid}/awards/${teamId}`, body),
  publish: (api: Api, cid: string) => api.post<AwardsOut>(`/campaigns/${cid}/awards/publish`, { acknowledge_integrity: true }),
  revise: (api: Api, cid: string, reason: string) => api.post<AwardsOut>(`/campaigns/${cid}/awards/revise`, { reason }),
  override: (api: Api, scoreId: string, body: OverrideRequest) => api.post<Scorecard>(`/judge-scores/${scoreId}/override`, body),
};

export const AWARD_OPTIONS: { value: AwardLabel; label: string }[] = [
  { value: '1st', label: '1st place' },
  { value: '2nd', label: '2nd place' },
  { value: '3rd', label: '3rd place' },
  { value: 'funding_prize', label: 'Funding prize' },
];

export const OVERRIDE_REASONS: { value: OverrideRequest['reason_category']; label: string }[] = [
  { value: 'evidence_misread', label: 'The AI misread the evidence' },
  { value: 'too_harsh', label: 'The score is too harsh' },
  { value: 'too_lenient', label: 'The score is too lenient' },
  { value: 'quote_not_supportive', label: 'The quotation does not support the score' },
  { value: 'escalated_manual_mark', label: 'Marked by hand (escalated criterion)' },
  { value: 'other', label: 'Another reason' },
];
