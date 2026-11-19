"use client";

import { Ban, Play, RefreshCw, RotateCcw, Scale } from "lucide-react";
import { Badge, type BadgeTone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Meter } from "@/components/ui/data";
import { useConfirm } from "@/components/ui/dialog";
import { Notice, ProgressLines } from "@/components/ui/feedback";
import { dateTime, num, relative } from "@/lib/format";
import { judgingApi, useJudgingMutation, type JudgeRun, type JudgingOverview } from "@/lib/queries/judging";

const RUN_TONE: Record<string, BadgeTone> = {
  queued: "neutral",
  running: "ai",
  waiting_for_model: "warning",
  completed: "success",
  failed: "danger",
  cancelled: "neutral",
};

type Line = { text: string; state: "done" | "active" | "pending" | "error" };

/** Turns a run's counters into the progress lines shown while the Judge works. */
function progressLines(run: JudgeRun, liveMessage: string | null): Line[] {
  const waiting = run.status === "waiting_for_model";
  const queued = run.status === "queued";
  const scoring = run.total_tasks > 0 ? `Scoring criteria: ${run.completed_tasks} of ${run.total_tasks}` : "Preparing the proposals";
  const lines: Line[] = [
    { text: "Run accepted. Proposals are frozen.", state: "done" },
    { text: queued ? "Waiting for a worker to pick up the run" : scoring, state: waiting ? "error" : "active" },
  ];
  if (waiting) lines.push({ text: run.status_message ?? "The AI provider is not answering. The run is waiting and will continue by itself.", state: "error" });
  else if (liveMessage ?? run.status_message) lines.push({ text: (liveMessage ?? run.status_message) as string, state: "done" });
  lines.push({ text: `Quotations checked against the text: ${run.verified_count} verified, ${run.escalated_count} escalated`, state: run.completed_tasks > 0 ? "active" : "pending" });
  lines.push({ text: "Calculating the proposed awards", state: "pending" });
  return lines;
}

export function RunPanel({
  campaignId,
  overview,
  liveMessage,
  hasResults,
}: {
  campaignId: string;
  overview: JudgingOverview;
  liveMessage: string | null;
  hasResults: boolean;
}) {
  const confirm = useConfirm();
  const start = useJudgingMutation(campaignId, () => judgingApi.startRun(campaignId), { success: "The AI Judge has started. You can leave this page." });
  const retry = useJudgingMutation(campaignId, (runId: string) => judgingApi.retryRun(runId), { success: "Trying the AI provider again." });
  const cancel = useJudgingMutation(campaignId, (runId: string) => judgingApi.cancelRun(runId), { success: "The run was cancelled." });

  const active = overview.runs.find((r) => r.is_active);
  const latest = overview.runs[0];
  const blocked = overview.blocked_reason;
  const canStart = overview.can_start_run && !blocked;

  async function onStart() {
    if (hasResults) {
      const { confirmed } = await confirm({
        title: "Run the AI Judge again?",
        message: "Every criterion is scored again and the proposed awards are recalculated from the new run. Marks you entered by hand on the old run will not carry over.",
        confirmLabel: "Run again",
      });
      if (!confirmed) return;
    }
    start.mutate(undefined);
  }

  return (
    <Card>
      <CardHeader
        icon={<Scale className="size-4 text-ai" />}
        title="AI Judge"
        description={`Configured as: ${overview.ai_judge_label}`}
        actions={
          active ? (
            <Button
              variant="secondary"
              size="sm"
              icon={<Ban />}
              loading={cancel.isPending}
              onClick={async () => {
                const { confirmed } = await confirm({
                  title: "Cancel this run?",
                  message: "Scores already saved are kept for the record, but no awards will be proposed from this run.",
                  confirmLabel: "Cancel run",
                  tone: "danger",
                });
                if (confirmed) cancel.mutate(active.id);
              }}
            >
              Cancel run
            </Button>
          ) : (
            <Button icon={hasResults ? <RotateCcw /> : <Play />} loading={start.isPending} disabled={!canStart} onClick={onStart}>
              {hasResults ? "Run again" : "Run AI Judge"}
            </Button>
          )
        }
      />
      <CardBody className="space-y-4">
        {blocked && (
          <Notice tone="danger" title="The AI Judge cannot run">
            {blocked}
          </Notice>
        )}
        {!blocked &&
          overview.ai_warnings.map((w) => (
            <Notice key={w} tone="warning">
              {w}
            </Notice>
          ))}
        {!blocked && !active && overview.start_problem && <Notice tone="neutral">{overview.start_problem}</Notice>}

        {active ? (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={RUN_TONE[active.status] ?? "neutral"} live={active.status === "running"}>
                {active.status_label}
              </Badge>
              <span className="text-[12.5px] text-fg-muted">Started {relative(active.started_at ?? active.created_at)}</span>
            </div>
            <Meter
              value={active.completed_tasks}
              max={Math.max(active.total_tasks, 1)}
              tone="ai"
              label="Judging progress"
              showValue={
                <>
                  <span>
                    <span className="num">{num(active.completed_tasks)}</span> of <span className="num">{num(active.total_tasks)}</span> criteria scored
                  </span>
                  <span className="num">{num(active.progress * 100)}%</span>
                </>
              }
            />
            <ProgressLines lines={progressLines(active, liveMessage)} active />
            {active.status === "waiting_for_model" && (
              <Notice
                tone="warning"
                title="Waiting for the AI provider"
                action={
                  <Button size="sm" variant="secondary" icon={<RefreshCw />} loading={retry.isPending} onClick={() => retry.mutate(active.id)}>
                    Retry now
                  </Button>
                }
              >
                Nothing is lost. The run keeps its place and continues when the provider answers.
              </Notice>
            )}
          </div>
        ) : latest ? (
          <div className="space-y-2 text-[13.5px]">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={RUN_TONE[latest.status] ?? "neutral"}>{latest.status_label}</Badge>
              <span className="text-fg-muted">Finished {dateTime(latest.finished_at ?? latest.created_at)}</span>
              {latest.is_stale && <Badge tone="warning">Out of date</Badge>}
            </div>
            {latest.status_message && <p className="text-fg-muted">{latest.status_message}</p>}
            {latest.is_stale && <Notice tone="warning">Investing was reopened after this run, so the scores no longer match the funding. Run the AI Judge again.</Notice>}
            {latest.status === "failed" && latest.error && (
              <Notice
                tone="danger"
                title="The run failed"
                action={
                  <Button size="sm" variant="secondary" loading={retry.isPending} onClick={() => retry.mutate(latest.id)}>
                    Retry
                  </Button>
                }
              >
                {latest.error}
              </Notice>
            )}
            <p className="text-[12.5px] text-fg-subtle">
              {latest.model_name} ({latest.provider}), prompt {latest.prompt_version}, <span className="num">{num(latest.input_tokens + latest.output_tokens)}</span> tokens
            </p>
          </div>
        ) : (
          !overview.start_problem &&
          !blocked && (
            <p className="text-[13.5px] text-fg-muted">
              The Judge reads each locked proposal and scores every rubric criterion. It must quote both the rubric and the proposal. Quotes that cannot be found word for word are escalated to you.
            </p>
          )
        )}
      </CardBody>
    </Card>
  );
}
