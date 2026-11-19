"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import type { components } from "@/lib/api-types";

type S = components["schemas"];
export type CampaignDetail = S["CampaignDetail"];
export type JudgingOverview = S["JudgingOverview"];
export type JudgeRun = S["JudgeRunOut"];
export type ProposalRow = S["ProposalRow"];
export type Scorecard = S["Scorecard"];
export type ScorecardCriterion = S["ScorecardCriterion"];
export type OverrideRequest = S["OverrideRequest"];
export type AwardsOut = S["AwardsOut"];
export type ResultsOut = S["ResultsOut"];
export type AwardLabel = NonNullable<ProposalRow["final_award"]>;
export type EvaluationSummary = S["EvaluationSummary"];
export type StudyStarted = S["StudyStarted"];
export type CitationSample = S["CitationSample"];
export type CitationSampleItem = S["CitationSampleItem"];
export type CitationVerdict = NonNullable<CitationSampleItem["verdict"]>;
export type BlindMarking = S["BlindMarking"];
export type IntegrityReport = S["IntegrityReport"];

/** Campaign states in which the Judge page is still locked. */
export const PRE_JUDGING = ["draft", "open", "funding"];

export function useCampaign(id: string) {
  return useQuery({ queryKey: ["campaign", id], queryFn: () => api.get<CampaignDetail>(`/campaigns/${id}`), enabled: !!id });
}

export function useJudging(id: string, enabled = true) {
  return useQuery({
    queryKey: ["judging", id],
    queryFn: () => api.get<JudgingOverview>(`/campaigns/${id}/judging`),
    enabled: !!id && enabled,
    // Live events refresh this; polling is only a fallback while a run is active.
    refetchInterval: (q) => (q.state.data?.runs.some((r) => r.is_active) ? 5000 : false),
  });
}

export function useIntegrityCount(id: string, enabled: boolean) {
  return useQuery({
    queryKey: ["integrity", id],
    queryFn: () => api.get<IntegrityReport>(`/campaigns/${id}/integrity`),
    enabled: !!id && enabled,
  });
}

export function usePublishedResults(id: string, enabled: boolean) {
  return useQuery({
    queryKey: ["results", id],
    queryFn: () => api.get<ResultsOut>(`/campaigns/${id}/results`),
    enabled: !!id && enabled,
  });
}

export function useScorecard(id: string, teamId: string) {
  return useQuery({
    queryKey: ["judging", id, "scorecard", teamId],
    queryFn: () => api.get<Scorecard>(`/campaigns/${id}/judging/teams/${teamId}`),
    enabled: !!id && !!teamId,
  });
}

export function useEvaluation(id: string, enabled = true) {
  return useQuery({
    queryKey: ["evaluation", id],
    queryFn: () => api.get<EvaluationSummary>(`/campaigns/${id}/evaluation`),
    enabled: !!id && enabled,
    refetchInterval: (q) => (q.state.data?.running.length ? 5000 : false),
  });
}

export function useBlindMarking(id: string, enabled = true) {
  return useQuery({
    queryKey: ["evaluation", id, "blind"],
    queryFn: () => api.get<BlindMarking>(`/campaigns/${id}/evaluation/blind-marking`),
    enabled: !!id && enabled,
  });
}

export function useCitationSample(id: string, enabled: boolean, size = 50) {
  return useQuery({
    queryKey: ["evaluation", id, "citations", size],
    queryFn: () => api.get<CitationSample>(`/campaigns/${id}/evaluation/citation-sample`, { size }),
    enabled: !!id && enabled,
  });
}

/** A mutation that toasts the server's message on failure and refreshes the judging caches. */
export function useJudgingMutation<TVars, TData>(
  cid: string,
  fn: (vars: TVars) => Promise<TData>,
  opts: { success?: string | ((d: TData) => string); also?: string[][] } = {},
) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ["judging", cid] });
      qc.invalidateQueries({ queryKey: ["evaluation", cid] });
      qc.invalidateQueries({ queryKey: ["campaign", cid] });
      qc.invalidateQueries({ queryKey: ["results", cid] });
      for (const key of opts.also ?? []) qc.invalidateQueries({ queryKey: key });
      if (opts.success) toast.success(typeof opts.success === "function" ? opts.success(data) : opts.success);
    },
    onError: (err) => toast.error(errorMessage(err)),
  });
}

export const judgingApi = {
  startRun: (cid: string) => api.post<JudgeRun>(`/campaigns/${cid}/judging/runs`),
  retryRun: (runId: string) => api.post<JudgeRun>(`/judge-runs/${runId}/retry`),
  cancelRun: (runId: string) => api.post<JudgeRun>(`/judge-runs/${runId}/cancel`),
  setAward: (cid: string, teamId: string, body: { final_award: AwardLabel | null; adjustment_note: string | null }) =>
    api.put<AwardsOut>(`/campaigns/${cid}/awards/${teamId}`, body),
  publish: (cid: string) => api.post<AwardsOut>(`/campaigns/${cid}/awards/publish`, { acknowledge_integrity: true }),
  revise: (cid: string, reason: string) => api.post<AwardsOut>(`/campaigns/${cid}/awards/revise`, { reason }),
  override: (scoreId: string, body: OverrideRequest) => api.post<Scorecard>(`/judge-scores/${scoreId}/override`, body),
};

export const AWARD_OPTIONS: { value: AwardLabel; label: string }[] = [
  { value: "1st", label: "1st place" },
  { value: "2nd", label: "2nd place" },
  { value: "3rd", label: "3rd place" },
  { value: "funding_prize", label: "Funding prize" },
];

export const OVERRIDE_REASONS: { value: OverrideRequest["reason_category"]; label: string }[] = [
  { value: "evidence_misread", label: "The AI misread the evidence" },
  { value: "too_harsh", label: "The score is too harsh" },
  { value: "too_lenient", label: "The score is too lenient" },
  { value: "quote_not_supportive", label: "The quotation does not support the score" },
  { value: "escalated_manual_mark", label: "Marked by hand (escalated criterion)" },
  { value: "other", label: "Another reason" },
];
