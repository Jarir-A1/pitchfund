"use client";

import type { ReactNode } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Notice } from "@/components/ui/feedback";
import { api } from "@/lib/api";
import { num, dateTime } from "@/lib/format";
import { useJudgingMutation, type EvaluationSummary, type StudyStarted } from "@/lib/queries/judging";

export type Stat = { value: number | null; p_value?: number | null; n?: number; note?: string | null };

export const statText = (s: Stat | undefined | null, digits = 2) => (!s || s.value === null || s.value === undefined ? "—" : num(s.value, digits));
export const pText = (p: number | null | undefined) => (p === null || p === undefined ? "—" : p < 0.001 ? "< 0.001" : num(p, 3));

/** Pass / fail badge. Never colour alone: the words say it too. */
export function PassBadge({ pass, passLabel = "Pass", failLabel = "Fail" }: { pass: boolean | null | undefined; passLabel?: string; failLabel?: string }) {
  if (pass === null || pass === undefined) return <Badge>Not enough data</Badge>;
  return pass ? <Badge tone="success">{passLabel}</Badge> : <Badge tone="danger">{failLabel}</Badge>;
}

/** A study section: a card with a title, what it measures, and the failure condition spelled out. */
export function Section({
  title,
  description,
  failure,
  actions,
  children,
}: {
  title: string;
  description: ReactNode;
  failure?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card>
      <CardHeader title={title} description={description} actions={actions} />
      <CardBody className="space-y-5">
        {failure && (
          <p className="rounded-[var(--r)] bg-surface-2 px-3 py-2 text-[13px] text-fg-muted">
            <span className="font-medium text-fg">Fails when: </span>
            {failure}
          </p>
        )}
        {children}
      </CardBody>
    </Card>
  );
}

/** One-line plain-English reading of a chart, shown next to it. */
export function ChartSummary({ children }: { children: ReactNode }) {
  return <p className="text-[13px] text-fg-muted">{children}</p>;
}

export function StartProblem({ summary }: { summary: EvaluationSummary }) {
  if (summary.can_start_studies || !summary.start_problem) return null;
  return <Notice tone="neutral">{summary.start_problem}</Notice>;
}

export function NoteLine({ note }: { note?: string | null }) {
  if (!note) return null;
  return <p className="text-[12.5px] text-fg-subtle">{note}</p>;
}

export function StudyDate({ at }: { at: string }) {
  return <span className="text-[12.5px] text-fg-subtle">Run {dateTime(at)}</span>;
}

/** Start one of the three run-based studies. Studies queue background runs (202). */
export function useStartStudy<T>(cid: string, path: string, name: string) {
  return useJudgingMutation(
    cid,
    (body: T) => api.post<StudyStarted>(`/campaigns/${cid}/evaluation/${path}`, body),
    {
      success: `${name} started. It runs in the background, so you can leave this page.`,
    },
  );
}

export function announceNote(res: StudyStarted) {
  if (res.note) toast.message(res.note);
}
