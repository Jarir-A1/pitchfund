"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { components } from "@/lib/api-types";

type S = components["schemas"];

export type CampaignDetail = S["CampaignDetail"];
export type NoticeOut = S["NoticeOut"];
export type PitchBrowse = S["PitchBrowse"];
export type PitchBrowseCard = S["PitchBrowseCard"];
export type PitchPageData = S["PitchPage"];
export type PitchProposal = S["PitchProposal"];
export type MyWallet = S["MyWallet"];
export type WalletEntry = S["WalletEntry"];
export type WalletHolding = S["WalletHolding"];
export type ResultsOut = S["ResultsOut"];
export type Scorecard = S["Scorecard"];
export type TeamRoom = S["TeamRoom"];
export type SubmissionView = S["SubmissionView"];
export type SubmissionVersion = S["SubmissionVersion"];
export type RubricView = S["RubricView"];
export type CoachHint = S["CoachHintOut"];
export type CoachSession = S["CoachSessionOut"];
export type CoachLimits = S["CoachLimits"];
export type ReviewResponse = S["ReviewResponse"];
export type AskResponse = S["AskResponse"];
export type LedgerActionResult = S["LedgerActionResult"];
export type SortKey = PitchBrowse["sort"];
export type BrowseFilter = PitchBrowse["filter"];
export type Award = NonNullable<S["PodiumEntry"]["award"]>;

export type Role = "student" | "investor";

export const CAMPAIGN_ACTIVE = ["open", "funding"];

/** The campaign the pages are in (also loaded by the layout guard, so it is usually cached). */
export function useCampaign(cid: string) {
  return useQuery({
    queryKey: ["campaign", cid],
    queryFn: () => api.get<CampaignDetail>(`/campaigns/${cid}`),
    enabled: !!cid,
  });
}

export function useNotice(cid: string, enabled = true) {
  return useQuery({
    queryKey: ["notice", cid],
    queryFn: () => api.get<NoticeOut>(`/me/notices/${cid}`),
    enabled: !!cid && enabled,
  });
}

export function usePitches(cid: string, params: { q: string; filter: BrowseFilter; sort: SortKey | "" }) {
  return useQuery({
    queryKey: ["pitches", cid, params],
    queryFn: () =>
      api.get<PitchBrowse>(`/campaigns/${cid}/pitches`, {
        q: params.q || undefined,
        filter: params.filter === "all" ? undefined : params.filter,
        sort: params.sort || undefined,
      }),
    enabled: !!cid,
    placeholderData: keepPreviousData,
  });
}

export function usePitch(tid: string) {
  return useQuery({
    queryKey: ["pitch", tid],
    queryFn: () => api.get<PitchPageData>(`/teams/${tid}/pitch`),
    enabled: !!tid,
  });
}

export function useProposal(tid: string, enabled: boolean) {
  return useQuery({
    queryKey: ["pitch", tid, "proposal"],
    queryFn: () => api.get<PitchProposal>(`/teams/${tid}/proposal`),
    enabled: !!tid && enabled,
    staleTime: 60_000,
  });
}

export function useWallet(cid: string) {
  return useQuery({
    queryKey: ["wallet", cid],
    queryFn: () => api.get<MyWallet>(`/campaigns/${cid}/wallet`),
    enabled: !!cid,
  });
}

export function useResults(cid: string) {
  return useQuery({
    queryKey: ["results", cid],
    queryFn: () => api.get<ResultsOut>(`/campaigns/${cid}/results`),
    enabled: !!cid,
  });
}

export function useRoom(tid: string | null | undefined) {
  return useQuery({
    queryKey: ["room", tid],
    queryFn: () => api.get<TeamRoom>(`/teams/${tid}/room`),
    enabled: !!tid,
  });
}

export function useSubmission(tid: string | null | undefined) {
  return useQuery({
    queryKey: ["submission", tid],
    queryFn: () => api.get<SubmissionView>(`/teams/${tid}/submission`),
    enabled: !!tid,
    // While a proposal is being processed, poll as a fallback to the live event.
    refetchInterval: (q) => (q.state.data?.current?.proposal?.status === "processing" ? 3000 : false),
  });
}

export function useRubric(cid: string) {
  return useQuery({
    queryKey: ["rubric", cid],
    queryFn: () => api.get<RubricView>(`/campaigns/${cid}/rubric`),
    enabled: !!cid,
  });
}

export function useCoachLimits(tid: string | null | undefined) {
  return useQuery({
    queryKey: ["coach-limits", tid],
    queryFn: () => api.get<CoachLimits>(`/teams/${tid}/coach/limits`),
    enabled: !!tid,
  });
}

export function useCoachSessions(tid: string | null | undefined) {
  return useQuery({
    queryKey: ["coach-sessions", tid],
    queryFn: () => api.get<{ sessions: CoachSession[]; total: number }>(`/teams/${tid}/coach/sessions`, { limit: 20 }),
    enabled: !!tid,
  });
}

/** After any money movement every figure on screen may change. */
export function useRefreshMoney(cid: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["pitches", cid] });
    qc.invalidateQueries({ queryKey: ["pitch"] });
    qc.invalidateQueries({ queryKey: ["wallet", cid] });
    qc.invalidateQueries({ queryKey: ["campaign", cid] });
    qc.invalidateQueries({ queryKey: ["room"] });
  };
}

export function useInvest(cid: string) {
  const refresh = useRefreshMoney(cid);
  return useMutation({
    mutationFn: (input: { team_id: string; amount: number }) =>
      api.post<LedgerActionResult>(`/campaigns/${cid}/investments`, input),
    onSuccess: refresh,
  });
}

export function useWithdrawInvestment(cid: string) {
  const refresh = useRefreshMoney(cid);
  return useMutation({
    mutationFn: (entryId: string) => api.post<LedgerActionResult>(`/investments/${entryId}/withdraw`),
    onSuccess: refresh,
  });
}

/** Routes for the current role. */
export function base(role: Role, cid: string) {
  return `/${role}/c/${cid}`;
}
