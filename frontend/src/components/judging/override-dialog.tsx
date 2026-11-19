"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select, Textarea } from "@/components/ui/field";
import { Notice } from "@/components/ui/feedback";
import { ApiError, errorMessage } from "@/lib/api";
import { score as fmtScore } from "@/lib/format";
import {
  judgingApi,
  OVERRIDE_REASONS,
  useJudgingMutation,
  type OverrideRequest,
  type ScorecardCriterion,
} from "@/lib/queries/judging";

/** Override a verified score, or mark an escalated criterion by hand (mark mode). */
export function OverrideDialog({
  campaignId,
  teamId,
  criterion,
  mode,
  open,
  onOpenChange,
}: {
  campaignId: string;
  teamId: string;
  criterion: ScorecardCriterion;
  mode: "override" | "mark";
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const mark = mode === "mark";
  // The dialog is mounted fresh each time it opens, so initial state is enough.
  const [value, setValue] = useState(criterion.effective_score !== null ? String(criterion.effective_score) : "");
  const [category, setCategory] = useState<OverrideRequest["reason_category"]>(mark ? "escalated_manual_mark" : "evidence_misread");
  const [text, setText] = useState("");
  const [errors, setErrors] = useState<{ score?: string; reason?: string; general?: string }>({});

  const save = useJudgingMutation(
    campaignId,
    (body: OverrideRequest) => judgingApi.override(criterion.score_id as string, body),
    { success: mark ? "Your mark was saved." : "The score was overridden.", also: [["judging", campaignId, "scorecard", teamId]] },
  );

  function submit() {
    const n = Number(value);
    const next: typeof errors = {};
    if (value.trim() === "" || Number.isNaN(n)) next.score = "Enter a score.";
    else if (n < 0 || n > criterion.max_score) next.score = `Enter a score between 0 and ${criterion.max_score}.`;
    else if (Math.abs(Math.round(n * 100) / 100 - n) > 1e-9) next.score = "Use at most two decimal places.";
    if (text.trim().length < 3) next.reason = "Write a short reason (at least 3 characters).";
    setErrors(next);
    if (next.score || next.reason || !criterion.score_id) return;
    save.mutate(
      { new_score: n, reason_category: category, reason_text: text.trim() },
      {
        onSuccess: () => onOpenChange(false),
        onError: (err) => {
          if (err instanceof ApiError && err.field === "new_score") setErrors({ score: err.message });
          else if (err instanceof ApiError && err.field === "reason_text") setErrors({ reason: err.message });
          else setErrors({ general: errorMessage(err) });
        },
      },
    );
  }

  const id = `override-${criterion.criterion_id}`;
  // Changing an existing hand mark still uses mark mode, because the criterion stays escalated.
  const remark = mark && criterion.overridden;
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={remark ? `Change your mark for ${criterion.code}` : mark ? `Mark ${criterion.code} by hand` : `Override ${criterion.code} score`}
      description={
        remark
          ? `Your current mark is ${fmtScore(criterion.effective_score, criterion.max_score)}. Enter the new score and say why it changed.`
          : mark
            ? "The AI could not find a quotation it could verify. Give your own score for this criterion."
            : `${criterion.title}. The AI scored ${fmtScore(criterion.ai_score, criterion.max_score)}. Your score replaces it in the totals.`
      }
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      footer={
        <>
          <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            {mark ? "Save mark" : "Save override"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {errors.general && <Notice tone="danger">{errors.general}</Notice>}
        <Field label={`New score (out of ${criterion.max_score})`} htmlFor={`${id}-score`} error={errors.score} required>
          <Input
            id={`${id}-score`}
            type="number"
            inputMode="decimal"
            min={0}
            max={criterion.max_score}
            step="0.01"
            value={value}
            invalid={!!errors.score}
            onChange={(e) => setValue(e.target.value)}
            trailing={<span className="text-[12.5px] text-fg-subtle">/ {criterion.max_score}</span>}
          />
        </Field>
        {!mark && (
          <Field label="Reason category" htmlFor={`${id}-cat`} required>
            <Select id={`${id}-cat`} value={category} onChange={(e) => setCategory(e.target.value as OverrideRequest["reason_category"])}>
              {OVERRIDE_REASONS.filter((r) => r.value !== "escalated_manual_mark").map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </Select>
          </Field>
        )}
        <Field label="Reason" htmlFor={`${id}-reason`} error={errors.reason} hint="Saved in the audit log. Students never see this text." required>
          <Textarea id={`${id}-reason`} rows={3} value={text} invalid={!!errors.reason} onChange={(e) => setText(e.target.value)} />
        </Field>
      </div>
    </Dialog>
  );
}
