import { inject } from '@angular/core';
import { QueryClient, injectMutation, injectQuery, keepPreviousData } from '@tanstack/angular-query';
import { Api } from '../api';
import type { components } from '../api-types';

type S = components['schemas'];

export type CampaignDetail = S['CampaignDetail'];
export type NoticeOut = S['NoticeOut'];
export type PitchBrowse = S['PitchBrowse'];
export type PitchBrowseCard = S['PitchBrowseCard'];
export type PitchPageData = S['PitchPage'];
export type PitchProposal = S['PitchProposal'];
export type MyWallet = S['MyWallet'];
export type WalletEntry = S['WalletEntry'];
export type WalletHolding = S['WalletHolding'];
export type ResultsOut = S['ResultsOut'];
export type Scorecard = S['Scorecard'];
export type TeamRoom = S['TeamRoom'];
export type SubmissionView = S['SubmissionView'];
export type SubmissionVersion = S['SubmissionVersion'];
export type RubricView = S['RubricView'];
export type CoachHint = S['CoachHintOut'];
export type CoachSession = S['CoachSessionOut'];
export type CoachLimits = S['CoachLimits'];
/** The answer to a Coach POST: the session (usually in_progress) plus the hourly allowance. */
export type CoachRequest = S['CoachRequestOut'];
export type LedgerActionResult = S['LedgerActionResult'];
export type SortKey = PitchBrowse['sort'];
export type BrowseFilter = PitchBrowse['filter'];
export type Award = NonNullable<S['PodiumEntry']['award']>;

export type ParticipantRole = 'student' | 'investor';

export const CAMPAIGN_ACTIVE = ['open', 'funding'];

type Id = () => string | null | undefined;
type On = () => boolean;
const always: On = () => true;

export function injectNotice(cid: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['notice', cid()],
    queryFn: () => api.get<NoticeOut>(`/me/notices/${cid()}`),
    enabled: !!cid() && enabled(),
  }));
}

export function injectPitches(cid: Id, params: () => { q: string; filter: BrowseFilter; sort: SortKey | '' }) {
  const api = inject(Api);
  return injectQuery(() => {
    const p = params();
    return {
      queryKey: ['pitches', cid(), p],
      queryFn: () =>
        api.get<PitchBrowse>(`/campaigns/${cid()}/pitches`, {
          q: p.q || undefined,
          filter: p.filter === 'all' ? undefined : p.filter,
          sort: p.sort || undefined,
        }),
      enabled: !!cid(),
      placeholderData: keepPreviousData,
    };
  });
}

export function injectPitch(tid: Id) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['pitch', tid()],
    queryFn: () => api.get<PitchPageData>(`/teams/${tid()}/pitch`),
    enabled: !!tid(),
  }));
}

export function injectProposal(tid: Id, enabled: On) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['pitch', tid(), 'proposal'],
    queryFn: () => api.get<PitchProposal>(`/teams/${tid()}/proposal`),
    enabled: !!tid() && enabled(),
    staleTime: 60_000,
  }));
}

export function injectWallet(cid: Id, enabled: On = always) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['wallet', cid()],
    queryFn: () => api.get<MyWallet>(`/campaigns/${cid()}/wallet`),
    enabled: !!cid() && enabled(),
    staleTime: 10_000,
  }));
}

export function injectResults(cid: Id) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['results', cid()],
    queryFn: () => api.get<ResultsOut>(`/campaigns/${cid()}/results`),
    enabled: !!cid(),
  }));
}

export function injectRoom(tid: Id) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['room', tid()],
    queryFn: () => api.get<TeamRoom>(`/teams/${tid()}/room`),
    enabled: !!tid(),
  }));
}

export function injectSubmission(tid: Id) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['submission', tid()],
    queryFn: () => api.get<SubmissionView>(`/teams/${tid()}/submission`),
    enabled: !!tid(),
    // While a proposal is being processed, poll as a fallback to the live event.
    refetchInterval: (q: { state: { data?: SubmissionView } }) => (q.state.data?.current?.proposal?.status === 'processing' ? 3000 : false),
  }));
}

/** The confirmed rubric as participants see it (its own cache key, not under ["campaign"]). */
export function injectParticipantRubric(cid: Id) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['rubric', cid()],
    queryFn: () => api.get<RubricView>(`/campaigns/${cid()}/rubric`),
    enabled: !!cid(),
  }));
}

export function injectCoachLimits(tid: Id) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['coach-limits', tid()],
    queryFn: () => api.get<CoachLimits>(`/teams/${tid()}/coach/limits`),
    enabled: !!tid(),
  }));
}

export function injectCoachSessions(tid: Id) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: ['coach-sessions', tid()],
    queryFn: () => api.get<{ sessions: CoachSession[]; total: number }>(`/teams/${tid()}/coach/sessions`, { limit: 20 }),
    enabled: !!tid(),
    // The Coach answers in the background: while a request is still running (for example
    // after a page reload), look again every few seconds until it has finished.
    refetchInterval: (query: { state: { data?: { sessions: CoachSession[] } } }) =>
      query.state.data?.sessions.some((s) => s.status === 'in_progress') ? 4000 : false,
  }));
}

/** After any money movement every figure on screen may change. */
export function injectRefreshMoney(cid: Id): () => void {
  const qc = inject(QueryClient);
  return () => {
    const id = cid();
    for (const queryKey of [['pitches', id], ['pitch'], ['wallet', id], ['campaign', id], ['room']]) {
      void qc.invalidateQueries({ queryKey });
    }
  };
}

export function injectInvest(cid: Id) {
  const api = inject(Api);
  const refresh = injectRefreshMoney(cid);
  return injectMutation(() => ({
    mutationFn: (input: { team_id: string; amount: number }) => api.post<LedgerActionResult>(`/campaigns/${cid()}/investments`, input),
    onSuccess: refresh,
  }));
}

export function injectWithdrawInvestment(cid: Id) {
  const api = inject(Api);
  const refresh = injectRefreshMoney(cid);
  return injectMutation(() => ({
    mutationFn: (entryId: string) => api.post<LedgerActionResult>(`/investments/${entryId}/withdraw`),
    onSuccess: refresh,
  }));
}

/** Routes for the current role. */
export function base(role: ParticipantRole, cid: string): string {
  return `/${role}/c/${cid}`;
}
