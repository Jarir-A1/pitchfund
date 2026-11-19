"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { PenLine } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardFooter, CardHeader, IconTile } from "@/components/ui/card";
import { Field, Input, Textarea } from "@/components/ui/field";
import { api, ApiError, errorMessage } from "@/lib/api";
import { relative } from "@/lib/format";
import type { TeamRoom } from "@/lib/queries/participant";

const IDEA_MAX = 160;
const SUMMARY_MAX = 900;
const HIGHLIGHT_MAX = 140;

function Counter({ value, max }: { value: string; max: number }) {
  const over = value.length > max;
  return (
    <span className={over ? "font-medium text-danger" : value.length > max * 0.9 ? "text-warning" : undefined}>
      <span className="num">{value.length}</span> / {max}
    </span>
  );
}

/** FR16: the pitch card investors see. Mount with key={updated_at} so it resets after a save elsewhere. */
export function PitchEditor({ room }: { room: TeamRoom }) {
  const qc = useQueryClient();
  const canEdit = room.permissions.can_edit_pitch;
  const [idea, setIdea] = useState(room.pitch.idea);
  const [summary, setSummary] = useState(room.pitch.summary);
  const [highlights, setHighlights] = useState<string[]>(() => [0, 1, 2].map((i) => room.pitch.highlights[i] ?? ""));
  const [errors, setErrors] = useState<Record<string, string>>({});

  const dirty =
    idea !== room.pitch.idea ||
    summary !== room.pitch.summary ||
    highlights.some((h, i) => h !== (room.pitch.highlights[i] ?? ""));
  const tooLong = idea.length > IDEA_MAX || summary.length > SUMMARY_MAX || highlights.some((h) => h.length > HIGHLIGHT_MAX);

  const save = useMutation({
    mutationFn: () =>
      api.patch(`/teams/${room.team_id}/pitch`, {
        idea: idea.trim(),
        summary: summary.trim(),
        highlights: highlights.map((h) => h.trim()).filter(Boolean),
      }),
    onSuccess: () => {
      setErrors({});
      toast.success("Pitch card saved.");
      qc.invalidateQueries({ queryKey: ["room", room.team_id] });
      qc.invalidateQueries({ queryKey: ["pitch"] });
      qc.invalidateQueries({ queryKey: ["pitches", room.campaign.id] });
    },
    onError: (e) => {
      if (e instanceof ApiError && e.field) setErrors({ [e.field.split(".")[0]]: e.message });
      else toast.error(errorMessage(e));
    },
  });

  return (
    <Card>
      <CardHeader
        title="Your pitch card"
        description="This is what investors and classmates read first."
        icon={<IconTile><PenLine /></IconTile>}
      />
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (canEdit && dirty && !tooLong) save.mutate();
        }}
        noValidate
      >
        <CardBody className="space-y-4">
          <Field label="The idea in one line" htmlFor="pitch-idea" error={errors.idea} aside={<Counter value={idea} max={IDEA_MAX} />}>
            <Input id="pitch-idea" value={idea} disabled={!canEdit} invalid={!!errors.idea} onChange={(e) => setIdea(e.target.value)} />
          </Field>
          <Field
            label="Summary"
            htmlFor="pitch-summary"
            error={errors.summary}
            hint="What problem you solve, for whom, and why your team can do it."
            aside={<Counter value={summary} max={SUMMARY_MAX} />}
          >
            <Textarea id="pitch-summary" rows={6} value={summary} disabled={!canEdit} invalid={!!errors.summary} onChange={(e) => setSummary(e.target.value)} />
          </Field>
          <fieldset className="space-y-2">
            <legend className="text-[13px] font-medium">Three highlights</legend>
            {highlights.map((h, i) => (
              <Field key={i} htmlFor={`pitch-highlight-${i}`} error={i === 0 ? errors.highlights : undefined}>
                <Input
                  id={`pitch-highlight-${i}`}
                  aria-label={`Highlight ${i + 1}`}
                  placeholder={`Highlight ${i + 1}`}
                  value={h}
                  disabled={!canEdit}
                  maxLength={HIGHLIGHT_MAX + 20}
                  onChange={(e) => setHighlights((prev) => prev.map((x, j) => (j === i ? e.target.value : x)))}
                />
              </Field>
            ))}
            <p className="text-[12.5px] text-fg-subtle">Short and concrete. Up to {HIGHLIGHT_MAX} characters each.</p>
          </fieldset>
        </CardBody>
        <CardFooter>
          <span className="text-[12.5px] text-fg-muted">
            {canEdit ? `Last saved ${relative(room.pitch.updated_at)}.` : "The pitch card is read-only now."}
          </span>
          {canEdit && (
            <div className="ml-auto flex gap-2">
              <Button
                variant="ghost"
                disabled={!dirty || save.isPending}
                onClick={() => {
                  setIdea(room.pitch.idea);
                  setSummary(room.pitch.summary);
                  setHighlights([0, 1, 2].map((i) => room.pitch.highlights[i] ?? ""));
                  setErrors({});
                }}
              >
                Discard changes
              </Button>
              <Button type="submit" loading={save.isPending} disabled={!dirty || tooLong}>
                Save pitch card
              </Button>
            </div>
          )}
        </CardFooter>
      </form>
    </Card>
  );
}
