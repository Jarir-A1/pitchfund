"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, Copy } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";
import { Crumbs } from "@/components/shell/crumbs";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Field, Input, Segmented, Select } from "@/components/ui/field";
import { Notice } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { api, ApiError, errorMessage } from "@/lib/api";
import { useMe } from "@/lib/auth";
import { date } from "@/lib/format";
import { campaignKeys, useCampaigns, type CampaignDetail } from "@/lib/queries/campaign";
import { cn } from "@/lib/utils";
import { campaignHref } from "./paths";
import { DetailsStep, FundingStep, NoticeStep, ReviewStep, ScoringStep, VisibilityStep } from "./wizard-steps";
import {
  defaultForm,
  formKeyOfField,
  stepOfField,
  toPayload,
  validateStep,
  WIZARD_STEPS,
  type Errors,
  type WizardForm,
  type WizardStepKey,
} from "./wizard-model";

type CloneResult = { campaign: CampaignDetail; copied: { rubric: boolean; criteria: number; brief: boolean; files: number } };

export function CampaignWizard() {
  const router = useRouter();
  const qc = useQueryClient();
  const params = useSearchParams();
  const me = useMe();
  const campaigns = useCampaigns();

  const [mode, setMode] = useState<"new" | "clone">(params.get("from") ? "clone" : "new");
  const [cloneFrom, setCloneFrom] = useState(params.get("from") ?? "");
  const [cloneTitle, setCloneTitle] = useState("");
  const [cloneError, setCloneError] = useState<string | null>(null);

  const [f, setF] = useState<WizardForm>(defaultForm);
  const [stepIndex, setStepIndex] = useState(0);
  const [reached, setReached] = useState(0);
  const [errors, setErrors] = useState<Errors>({});
  const [formError, setFormError] = useState<string | null>(null);

  const step = WIZARD_STEPS[stepIndex];
  const lecturer = me.data?.user.full_name ?? "";
  const previous = campaigns.data?.campaigns ?? [];

  const set = <K extends keyof WizardForm>(key: K, value: WizardForm[K]) => {
    setF((prev) => ({ ...prev, [key]: value }));
    if (errors[key]) setErrors((prev) => ({ ...prev, [key]: undefined }));
  };

  function goTo(index: number) {
    setStepIndex(index);
    setFormError(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function next() {
    const found = validateStep(step.key, f);
    setErrors(found);
    if (Object.keys(found).length) return;
    const to = Math.min(stepIndex + 1, WIZARD_STEPS.length - 1);
    setReached((r) => Math.max(r, to));
    goTo(to);
  }

  const create = useMutation({
    mutationFn: () => api.post<CampaignDetail>("/campaigns", toPayload(f)),
    onSuccess: async (campaign) => {
      await qc.invalidateQueries({ queryKey: campaignKeys.list });
      toast.success(`${campaign.title} created as a draft.`);
      router.push(campaignHref(campaign.id, "rubric"));
    },
    onError: (err) => {
      if (err instanceof ApiError && err.field) {
        const key = formKeyOfField(err.field);
        setErrors({ [key]: err.message });
        const idx = WIZARD_STEPS.findIndex((s) => s.key === stepOfField(err.field!));
        goTo(Math.max(idx, 0));
        setFormError(null);
      } else {
        setFormError(errorMessage(err));
      }
    },
  });

  const clone = useMutation({
    mutationFn: () => api.post<CloneResult>(`/campaigns/${cloneFrom}/clone`, { title: cloneTitle.trim() }),
    onSuccess: async (res) => {
      await qc.invalidateQueries({ queryKey: campaignKeys.list });
      toast.success(`${res.campaign.title} created from a previous campaign.`);
      router.push(campaignHref(res.campaign.id, "settings"));
    },
    onError: (err) => setCloneError(errorMessage(err)),
  });

  function submitClone() {
    setCloneError(null);
    if (!cloneFrom) return setCloneError("Choose the campaign to copy.");
    if (!cloneTitle.trim()) return setCloneError("Give the new campaign a title.");
    clone.mutate();
  }

  const isReview = step.key === "review";

  return (
    <>
      <Crumbs items={[{ label: "Campaigns", href: "/lecturer" }, { label: "New campaign" }]} />
      <PageHeader title="Create a campaign" description="Six short steps. You can change most things later, and nothing is visible to students until you open the campaign." />

      {previous.length > 0 && (
        <Card className="mb-5">
          <CardBody className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <div className="text-[14px] font-medium">How do you want to start?</div>
              <p className="mt-0.5 text-[13px] text-fg-muted">Copy a previous campaign to reuse its rules, rubric and brief for a new cohort.</p>
            </div>
            <Segmented
              label="How to start"
              value={mode}
              onChange={setMode}
              options={[
                { value: "new", label: "Start from scratch" },
                { value: "clone", label: "Copy a previous campaign" },
              ]}
            />
          </CardBody>
        </Card>
      )}

      {mode === "clone" ? (
        <Card>
          <CardHeader title="Copy a previous campaign" description="The new campaign is a draft. Teams, investors, funding and results are not copied." icon={<Copy className="size-4 text-fg-subtle" aria-hidden />} />
          <CardBody className="max-w-[640px] space-y-5">
            <Field label="Campaign to copy" htmlFor="cl-from" required>
              <Select id="cl-from" value={cloneFrom} onChange={(e) => setCloneFrom(e.target.value)}>
                <option value="">Choose a campaign</option>
                {previous.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.title} ({c.status_label}, {date(c.created_at)})
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Title of the new campaign" htmlFor="cl-title" required>
              <Input id="cl-title" value={cloneTitle} onChange={(e) => setCloneTitle(e.target.value)} placeholder="ENT302 Venture Lab, next semester" autoComplete="off" />
            </Field>
            {cloneError && <Notice tone="danger">{cloneError}</Notice>}
            <div className="flex gap-2">
              <Button onClick={submitClone} loading={clone.isPending}>
                Create copy
              </Button>
              <Button variant="ghost" onClick={() => router.push("/lecturer")}>
                Cancel
              </Button>
            </div>
          </CardBody>
        </Card>
      ) : (
        <>
          <nav aria-label="Steps" className="mb-6">
            <ol className="flex gap-1 overflow-x-auto border-b border-line pb-px">
              {WIZARD_STEPS.map((s, i) => {
                const done = i < stepIndex || (i <= reached && i !== stepIndex);
                const current = i === stepIndex;
                const clickable = i <= reached;
                return (
                  <li key={s.key} className="shrink-0">
                    <button
                      type="button"
                      disabled={!clickable}
                      onClick={() => goTo(i)}
                      aria-current={current ? "step" : undefined}
                      className={cn(
                        "-mb-px flex h-10 items-center gap-2 border-b-2 px-2.5 text-[13.5px] font-medium",
                        current ? "border-primary text-fg" : "border-transparent text-fg-muted",
                        clickable && !current && "hover:text-fg",
                        !clickable && "cursor-default opacity-60",
                      )}
                    >
                      <span
                        className={cn(
                          "num inline-flex size-5 items-center justify-center rounded-full border text-[11.5px]",
                          current ? "border-primary bg-primary text-on-fill" : done ? "border-success-line bg-success-soft text-success" : "border-line-strong text-fg-subtle",
                        )}
                      >
                        {done && !current ? <Check className="size-3" strokeWidth={3} aria-hidden /> : i + 1}
                      </span>
                      <span className="hidden sm:inline">{s.label}</span>
                      <span className="sr-only sm:hidden">{s.label}</span>
                    </button>
                  </li>
                );
              })}
            </ol>
            <p className="mt-3 text-[13px] text-fg-muted sm:hidden">
              Step {stepIndex + 1} of {WIZARD_STEPS.length}: {step.label}
            </p>
          </nav>

          <StepBody stepKey={step.key} f={f} set={set} errors={errors} lecturer={lecturer} onEdit={(k) => goTo(WIZARD_STEPS.findIndex((s) => s.key === k))} />

          {formError && (
            <Notice tone="danger" title="We could not create the campaign" className="mt-5">
              {formError}
            </Notice>
          )}

          <div className="mt-6 flex items-center justify-between gap-3 border-t border-line pt-5">
            <Button variant="secondary" icon={<ArrowLeft />} onClick={() => (stepIndex === 0 ? router.push("/lecturer") : goTo(stepIndex - 1))}>
              {stepIndex === 0 ? "Cancel" : "Back"}
            </Button>
            {isReview ? (
              <Button
                loading={create.isPending}
                onClick={() => {
                  setFormError(null);
                  for (const s of WIZARD_STEPS) {
                    const found = validateStep(s.key, f);
                    if (Object.keys(found).length) {
                      setErrors(found);
                      goTo(WIZARD_STEPS.findIndex((x) => x.key === s.key));
                      return;
                    }
                  }
                  create.mutate();
                }}
              >
                Create campaign
              </Button>
            ) : (
              <Button onClick={next}>
                Continue
                <ArrowRight />
              </Button>
            )}
          </div>
        </>
      )}
    </>
  );
}

function StepBody({
  stepKey,
  f,
  set,
  errors,
  lecturer,
  onEdit,
}: {
  stepKey: WizardStepKey;
  f: WizardForm;
  set: <K extends keyof WizardForm>(key: K, value: WizardForm[K]) => void;
  errors: Errors;
  lecturer: string;
  onEdit: (k: WizardStepKey) => void;
}) {
  const props = { f, set, errors };
  switch (stepKey) {
    case "details":
      return <DetailsStep {...props} />;
    case "funding":
      return <FundingStep {...props} />;
    case "scoring":
      return <ScoringStep {...props} />;
    case "visibility":
      return <VisibilityStep {...props} />;
    case "notice":
      return <NoticeStep {...props} lecturer={lecturer} />;
    case "review":
      return <ReviewStep f={f} onEdit={onEdit} lecturer={lecturer} />;
  }
}
