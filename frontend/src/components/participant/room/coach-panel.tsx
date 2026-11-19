"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ListChecks, ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { Meter } from "@/components/ui/data";
import { Notice, ProgressLines, Skeleton } from "@/components/ui/feedback";
import { Field, Segmented, Textarea } from "@/components/ui/field";
import { TabPanel, Tabs } from "@/components/ui/menu";
import { QuoteBlock } from "@/components/ui/quote";
import { api, ApiError, errorMessage } from "@/lib/api";
import { relative, time } from "@/lib/format";
import {
  useCoachLimits,
  useCoachSessions,
  useSubmission,
  type AskResponse,
  type CoachHint,
  type CoachLimits,
  type CoachSession,
  type ReviewResponse,
} from "@/lib/queries/participant";

/* A common shape for a fresh result and for a past session. */
type View = {
  id: string;
  mode: "review" | "ask";
  status: "completed" | "refused" | "failed" | "in_progress";
  at: string;
  question?: string | null;
  answer?: string | null;
  rubricQuote?: string | null;
  briefQuote?: string | null;
  refusal?: CoachSession["refusal"];
  items: CoachHint[];
  withheld: number;
  withheldNote?: string | null;
  neutralised?: number;
  error?: string | null;
  model: CoachSession["model"];
  boundary?: string;
  source?: "proposal" | "draft";
};

const fromReview = (r: ReviewResponse): View => ({
  id: r.session_id,
  mode: "review",
  status: "completed",
  at: r.created_at,
  items: r.items,
  withheld: r.withheld,
  neutralised: r.neutralised_passages,
  model: r.model,
  boundary: r.boundary_note,
  source: r.source,
});
const fromAsk = (r: AskResponse): View => ({
  id: r.session_id,
  mode: "ask",
  status: r.status,
  at: r.created_at,
  question: r.question,
  answer: r.answer,
  rubricQuote: r.rubric_quote,
  briefQuote: r.brief_quote,
  refusal: r.refusal,
  items: [],
  withheld: r.withheld ? 1 : 0,
  withheldNote: r.withheld_note,
  model: r.model,
  boundary: r.boundary_note,
});
const fromSession = (s: CoachSession): View => ({
  id: s.id,
  mode: s.mode,
  status: s.status,
  at: s.created_at,
  question: s.question,
  answer: s.answer,
  rubricQuote: s.rubric_quote,
  briefQuote: s.brief_quote,
  refusal: s.refusal,
  items: s.items ?? [],
  withheld: s.withheld,
  error: s.error,
  model: s.model,
});

const GROUPS: { status: CoachHint["status"]; title: string; tone: "danger" | "warning" | "success"; text: string }[] = [
  { status: "not_addressed", title: "Not addressed", tone: "danger", text: "A marker would not find this in your draft." },
  { status: "thin", title: "Thin", tone: "warning", text: "It is there, but a marker would want more." },
  { status: "addressed", title: "Addressed", tone: "success", text: "A marker can find this." },
];

const SEVERITY = {
  high: { label: "High priority", tone: "danger" as const },
  medium: { label: "Medium priority", tone: "warning" as const },
  low: { label: "Low priority", tone: "neutral" as const },
};

function Hint({ h }: { h: CoachHint }) {
  return (
    <li className="space-y-2.5 rounded-[var(--r-lg)] border border-line bg-surface p-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="text-[14px] font-semibold">{h.criterion_title}</h4>
        <span className="num text-[12px] text-fg-subtle">{h.criterion_code}</span>
        {h.status !== "addressed" && <Badge tone={SEVERITY[h.severity].tone}>{SEVERITY[h.severity].label}</Badge>}
      </div>
      <QuoteBlock source="The rubric says" tone="rubric">{h.rubric_quote}</QuoteBlock>
      <p className="text-[13.5px] leading-relaxed text-fg">{h.observation}</p>
      {h.question && (
        <p className="text-[13.5px] leading-relaxed text-fg-muted">
          <span className="font-medium text-fg">A marker may ask: </span>
          {h.question}
        </p>
      )}
      {h.draft_quote && <QuoteBlock source="In your draft" tone="draft">{h.draft_quote}</QuoteBlock>}
    </li>
  );
}

function ModelLine({ v }: { v: View }) {
  return (
    <div className="flex flex-wrap items-center gap-2 text-[12px] text-fg-subtle">
      <span>{v.model.label}</span>
      {v.model.offline && (
        <Badge tone="neutral" title="No outside AI service was used. This is the built-in checker.">
          Offline
        </Badge>
      )}
      <span>· {relative(v.at)}</span>
    </div>
  );
}

function SessionBody({ v }: { v: View }) {
  if (v.status === "failed") {
    return (
      <Notice tone="danger" title="This request did not finish">
        {v.error ?? "Something went wrong. It was not counted against your limit."}
      </Notice>
    );
  }

  if (v.mode === "ask") {
    return (
      <div className="space-y-3">
        {v.question && <p className="text-[13.5px]"><span className="font-medium">You asked: </span>{v.question}</p>}
        {v.status === "refused" && v.refusal ? (
          <div className="space-y-3 rounded-[var(--r-lg)] border border-warning-line bg-warning-soft p-3.5">
            <div className="flex items-center gap-2 text-[13.5px] font-semibold">
              <ShieldAlert className="size-4 text-warning" aria-hidden /> The Coach cannot answer that
            </div>
            <dl className="space-y-2 text-[13.5px]">
              <div>
                <dt className="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">What you asked</dt>
                <dd>{v.refusal.asked}</dd>
              </div>
              <div>
                <dt className="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Why it cannot help</dt>
                <dd>{v.refusal.why}</dd>
              </div>
              <div>
                <dt className="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">What the Coach can do instead</dt>
                <dd>{v.refusal.instead.replace(/^What the Coach can do instead:\s*/i, "")}</dd>
              </div>
            </dl>
          </div>
        ) : v.withheld ? (
          <Notice tone="warning" title="The answer was withheld">
            {v.withheldNote ?? "It broke the Coach's rules, so it is not shown. Try asking about the brief or the rubric."}
          </Notice>
        ) : (
          <div className="space-y-2.5">
            {v.answer && <p className="whitespace-pre-wrap text-[13.5px] leading-relaxed">{v.answer}</p>}
            {v.rubricQuote && <QuoteBlock source="The rubric says" tone="rubric">{v.rubricQuote}</QuoteBlock>}
            {v.briefQuote && <QuoteBlock source="The brief says" tone="brief">{v.briefQuote}</QuoteBlock>}
          </div>
        )}
        <ModelLine v={v} />
      </div>
    );
  }

  const total = v.items.length;
  return (
    <div className="space-y-4">
      <p className="text-[13px] text-fg-muted">
        {v.source === "draft" ? "Checked your pasted text." : v.source === "proposal" ? "Checked your uploaded proposal." : "Draft check."}{" "}
        <span className="num">{total}</span> {total === 1 ? "criterion" : "criteria"} reviewed.
      </p>
      {GROUPS.map((g) => {
        const items = v.items.filter((h) => h.status === g.status);
        if (!items.length) return null;
        return (
          <section key={g.status} aria-label={g.title}>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <Badge tone={g.tone}>{g.title}</Badge>
              <span className="num text-[12.5px] text-fg-muted">{items.length}</span>
              <span className="text-[12.5px] text-fg-subtle">{g.text}</span>
            </div>
            <ul className="space-y-2.5">
              {items.map((h) => (
                <Hint key={h.id} h={h} />
              ))}
            </ul>
          </section>
        );
      })}
      {total === 0 && <p className="text-[13.5px] text-fg-muted">The Coach returned no hints for this draft.</p>}
      {v.withheld > 0 && (
        <Notice tone="neutral" icon={ShieldAlert} title={`${v.withheld} ${v.withheld === 1 ? "hint" : "hints"} withheld by the integrity filter`}>
          A hint is hidden when its quotation cannot be found word for word in the rubric or in your draft.
        </Notice>
      )}
      {!!v.neutralised && v.neutralised > 0 && (
        <Notice tone="warning" title="Some of your text was neutralised">
          {v.neutralised} {v.neutralised === 1 ? "passage" : "passages"} that read like instructions to an AI were replaced before the Coach read your draft.
        </Notice>
      )}
      {v.boundary && <p className="text-[12.5px] text-fg-subtle">{v.boundary}</p>}
      <ModelLine v={v} />
    </div>
  );
}

function useStepper(running: boolean, steps: number) {
  const [step, setStep] = useState(0);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setStep((s) => Math.min(s + 1, steps - 1)), 1400);
    return () => {
      clearInterval(t);
      setStep(0);
    };
  }, [running, steps]);
  return step;
}

function Progress({ labels, step, active }: { labels: string[]; step: number; active: boolean }) {
  return (
    <div className="rounded-[var(--r-lg)] border border-ai-line bg-ai-soft p-3.5">
      <ProgressLines
        active={active}
        lines={labels.map((text, i) => ({ text, state: i < step ? "done" : i === step ? "active" : "pending" }))}
      />
    </div>
  );
}

const REVIEW_STEPS = ["Reading the rubric", "Reading your draft", "Matching each criterion to your text", "Checking every quote against its source"];
const ASK_STEPS = ["Reading your question", "Looking in the rubric and the brief", "Checking the answer against the Coach's rules"];

function LimitLine({ limits }: { limits: CoachLimits | undefined }) {
  if (!limits) return <Skeleton className="h-8" />;
  if (!limits.available) {
    return <Notice tone="neutral" title="The Coach is not available right now">{limits.reason ?? "It is available while the campaign is open or in funding."}</Notice>;
  }
  return (
    <div>
      <Meter value={limits.used} max={Math.max(limits.hourly_limit, 1)} size="sm" tone={limits.remaining === 0 ? "danger" : "ai"} label="Coach requests used this hour" />
      <p className="mt-1.5 text-[12.5px] text-fg-muted" aria-live="polite">
        <span className="num font-medium text-fg">{limits.remaining}</span> of <span className="num">{limits.hourly_limit}</span> requests left this hour.
        {limits.remaining === 0 && limits.resets_at && ` You can ask again at ${time(limits.resets_at)}.`}
      </p>
    </div>
  );
}

export function CoachPanel({ tid, canUse }: { tid: string; canUse: boolean }) {
  const qc = useQueryClient();
  const limitsQuery = useCoachLimits(tid);
  const sessions = useCoachSessions(tid);
  const submission = useSubmission(tid);
  const limits = limitsQuery.data;

  const [tab, setTab] = useState("review");
  const [source, setSource] = useState<"proposal" | "paste">("proposal");
  const [draft, setDraft] = useState("");
  const [question, setQuestion] = useState("");
  const [latest, setLatest] = useState<View | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fieldError, setFieldError] = useState<string | null>(null);

  const proposal = submission.data?.current?.proposal ?? null;
  const proposalReady = proposal?.status === "ready";
  const blocked = !canUse || !limits?.available || limits.remaining <= 0;

  const done = (l: CoachLimits) => {
    qc.setQueryData(["coach-limits", tid], l);
    qc.invalidateQueries({ queryKey: ["coach-sessions", tid] });
  };
  const failed = (e: unknown) => {
    qc.invalidateQueries({ queryKey: ["coach-limits", tid] });
    if (e instanceof ApiError && e.field) setFieldError(e.message);
    else setError(errorMessage(e));
  };

  const review = useMutation({
    mutationFn: () => api.post<ReviewResponse>(`/teams/${tid}/coach/review`, source === "paste" ? { draft_text: draft } : {}),
    onMutate: () => {
      setError(null);
      setFieldError(null);
    },
    onSuccess: (r) => {
      setLatest(fromReview(r));
      done(r.limits);
      toast.success("Your draft check is ready.");
    },
    onError: failed,
  });
  const ask = useMutation({
    mutationFn: () => api.post<AskResponse>(`/teams/${tid}/coach/ask`, { question: question.trim() }),
    onMutate: () => {
      setError(null);
      setFieldError(null);
    },
    onSuccess: (r) => {
      setLatest(fromAsk(r));
      done(r.limits);
      if (!r.refused) setQuestion("");
    },
    onError: failed,
  });

  const reviewStep = useStepper(review.isPending, REVIEW_STEPS.length);
  const askStep = useStepper(ask.isPending, ASK_STEPS.length);
  const history = (sessions.data?.sessions ?? []).filter((s) => s.id !== latest?.id).map(fromSession);
  const shown = latest && latest.mode === tab ? latest : null;

  return (
    <Card>
      <CardHeader
        title="Pitch Coach"
        description="Checks your draft against the rubric and tells you what is missing. It never writes your text."
        icon={<IconTile tone="ai"><ListChecks /></IconTile>}
      />
      <CardBody className="space-y-4">
        <LimitLine limits={limits} />

        <Tabs
          value={tab}
          onValueChange={setTab}
          items={[
            { value: "review", label: "Check my draft" },
            { value: "ask", label: "Ask a question" },
          ]}
        >
          <TabPanel value="review" className="space-y-4">
            <Segmented
              label="Draft source"
              value={source}
              onChange={setSource}
              options={[
                { value: "proposal", label: "My uploaded proposal" },
                { value: "paste", label: "Paste text" },
              ]}
            />
            {source === "proposal" ? (
              <p className="text-[13.5px] text-fg-muted">
                {proposalReady
                  ? `The Coach will read ${proposal?.filename}.`
                  : proposal?.status === "processing"
                    ? "Your proposal is still being checked. Try again in a moment."
                    : "Upload a proposal first, or paste some text instead."}
              </p>
            ) : (
              <Field
                label="Your draft"
                htmlFor="coach-draft"
                error={fieldError}
                hint="Paste any part of your proposal. Up to 30,000 characters."
                aside={<span className="num">{draft.length.toLocaleString("en-MY")} / 30,000</span>}
              >
                <Textarea id="coach-draft" rows={8} maxLength={30000} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Paste your draft here" invalid={!!fieldError} />
              </Field>
            )}
            <Button
              icon={<ListChecks />}
              loading={review.isPending}
              disabled={blocked || ask.isPending || (source === "proposal" ? !proposalReady : draft.trim().length < 20)}
              onClick={() => review.mutate()}
            >
              {latest?.mode === "review" ? "Check my draft again" : "Check my draft"}
            </Button>
            {review.isPending && <Progress labels={REVIEW_STEPS} step={reviewStep} active />}
          </TabPanel>

          <TabPanel value="ask" className="space-y-4">
            <Field
              label="Your question"
              htmlFor="coach-question"
              error={fieldError}
              hint="Ask about the brief or the rubric. The Coach will not write answers for you."
              aside={<span className="num">{question.length} / 800</span>}
            >
              <Textarea id="coach-question" rows={3} maxLength={800} value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="For example: what does a strong market analysis need to show?" invalid={!!fieldError} />
            </Field>
            <Button loading={ask.isPending} disabled={blocked || review.isPending || question.trim().length < 3} onClick={() => ask.mutate()}>
              Ask the Coach
            </Button>
            {ask.isPending && <Progress labels={ASK_STEPS} step={askStep} active />}
          </TabPanel>
        </Tabs>

        {error && (
          <Notice tone="danger" title="The Coach could not help this time">
            {error}
          </Notice>
        )}

        {shown && !review.isPending && !ask.isPending && (
          <div className="border-t border-line pt-4" aria-live="polite">
            <SessionBody v={shown} />
          </div>
        )}

        <div className="border-t border-line pt-3">
          <h3 className="mb-2 text-[13px] font-semibold">Your earlier requests</h3>
          {sessions.isLoading ? (
            <Skeleton className="h-10" />
          ) : history.length === 0 ? (
            <p className="text-[13px] text-fg-muted">Nothing yet. Your checks and questions are kept here for your team.</p>
          ) : (
            <ul className="space-y-1.5">
              {history.map((v) => (
                <li key={v.id}>
                  <details className="group rounded-[var(--r)] border border-line">
                    <summary className="flex cursor-pointer list-none flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-[13px] [&::-webkit-details-marker]:hidden">
                      <Badge tone={v.mode === "review" ? "ai" : "neutral"}>{v.mode === "review" ? "Draft check" : "Question"}</Badge>
                      <span className="min-w-0 flex-1 truncate text-fg-muted">
                        {v.mode === "ask"
                          ? v.question
                          : v.status === "failed"
                            ? "Did not finish"
                            : `${v.items.length} hints${v.withheld ? `, ${v.withheld} withheld` : ""}`}
                      </span>
                      {v.status === "refused" && <Badge tone="warning">Declined</Badge>}
                      {v.status === "failed" && <Badge tone="danger">Failed</Badge>}
                      <span className="text-fg-subtle">{relative(v.at)}</span>
                    </summary>
                    <div className="border-t border-line p-3">
                      <SessionBody v={v} />
                    </div>
                  </details>
                </li>
              ))}
            </ul>
          )}
        </div>
      </CardBody>
    </Card>
  );
}
