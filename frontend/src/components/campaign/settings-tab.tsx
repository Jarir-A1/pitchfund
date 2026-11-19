"use client";

import { useMutation } from "@tanstack/react-query";
import { Lock } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardFooter } from "@/components/ui/card";
import { useConfirm } from "@/components/ui/dialog";
import { Notice } from "@/components/ui/feedback";
import { Field, Input, Switch, Textarea } from "@/components/ui/field";
import { api, ApiError, errorMessage } from "@/lib/api";
import {
  BACKER_VISIBILITY,
  FUNDING_VISIBILITY,
  fromDateInput,
  SCORING_MODES,
  toDateInput,
  useRefreshCampaign,
  type BackerVisibility,
  type CampaignDetail,
  type CampaignUpdate,
  type FundingVisibility,
  type ScoringMode,
} from "@/lib/queries/campaign";
import { Group } from "./common";
import { ChoiceList, NumberField } from "./wizard-steps";

type Form = {
  title: string;
  module_code: string;
  description: string;
  opens_on: string;
  closes_on: string;
  student_opening_balance: string;
  investor_opening_balance: string;
  investment_cap: string;
  min_distinct_allocations: string;
  exclude_incomplete_wallets: boolean;
  scoring_mode: ScoringMode;
  funding_percent: number;
  funding_visibility: FundingVisibility;
  funding_threshold: string;
  backer_visibility: BackerVisibility;
  anonymised_display: boolean;
  external_investors_enabled: boolean;
  show_ranking_to_participants: boolean;
  coach_hourly_limit: string;
  retention_days: string;
  data_notice: string;
};

type UpdateResult = { campaign: CampaignDetail; changes: Record<string, unknown[]>; wallets_updated: number; warnings?: string[] };

const LABELS: Record<string, string> = {
  title: "Title",
  module_code: "Module code",
  description: "Description",
  opens_at: "Opening date",
  closes_at: "Closing date",
  student_opening_balance: "Student balance",
  investor_opening_balance: "Investor balance",
  investment_cap: "Cap per team",
  min_distinct_allocations: "Teams to back at least",
  exclude_incomplete_wallets: "Incomplete wallets",
  scoring_mode: "Scoring mode",
  rubric_weight: "Rubric weight",
  funding_weight: "Funding weight",
  funding_visibility: "Funding totals",
  funding_threshold: "Investment threshold",
  backer_visibility: "Backer visibility",
  anonymised_display: "Teams shown by code",
  external_investors_enabled: "External investors",
  show_ranking_to_participants: "Ranking after publication",
  coach_hourly_limit: "Coach limit",
  retention_days: "Retention",
  data_notice: "Data notice",
};

function fromCampaign(c: CampaignDetail): Form {
  return {
    title: c.title,
    module_code: c.module_code ?? "",
    description: c.description,
    opens_on: toDateInput(c.opens_at),
    closes_on: toDateInput(c.closes_at),
    student_opening_balance: String(c.student_opening_balance),
    investor_opening_balance: String(c.investor_opening_balance),
    investment_cap: String(c.investment_cap),
    min_distinct_allocations: String(c.min_distinct_allocations),
    exclude_incomplete_wallets: c.exclude_incomplete_wallets,
    scoring_mode: c.scoring_mode,
    // A graded campaign shows its real weight, even 0%. A separate prize stores 0 by design, so the slider starts at the usual 10%.
    funding_percent: c.scoring_mode === "graded" ? Math.round(c.funding_weight * 100) : 10,
    funding_visibility: c.funding_visibility,
    funding_threshold: String(c.manage?.funding_threshold ?? 10),
    backer_visibility: c.backer_visibility,
    anonymised_display: c.anonymised_display,
    external_investors_enabled: c.external_investors_enabled,
    show_ranking_to_participants: c.manage?.show_ranking_to_participants ?? true,
    coach_hourly_limit: String(c.manage?.coach_hourly_limit ?? 10),
    retention_days: String(c.retention_days),
    data_notice: c.data_notice,
  };
}

/** Server field name -> form field name, so an API error lands under the right control. */
const FORM_KEY: Record<string, keyof Form> = { opens_at: "opens_on", closes_at: "closes_on", funding_weight: "funding_percent", rubric_weight: "funding_percent" };

export function SettingsTab({ campaign }: { campaign: CampaignDetail }) {
  // Re-create the form whenever the saved settings change (a save here, or another tab or device).
  return <SettingsForm key={`${campaign.id}-${campaign.settings_version}-${campaign.status}`} campaign={campaign} />;
}

function SettingsForm({ campaign }: { campaign: CampaignDetail }) {
  const confirm = useConfirm();
  const refresh = useRefreshCampaign(campaign.id);
  const base = fromCampaign(campaign);
  const [f, setF] = useState<Form>(base);
  const [errors, setErrors] = useState<Partial<Record<keyof Form, string>>>({});
  const [formError, setFormError] = useState<string | null>(null);

  const manage = campaign.manage;
  const locked = (key: string) => (manage?.locked_fields ?? []).includes(key);
  const draft = campaign.status === "draft";
  const readOnly = campaign.status === "archived" || !manage;

  const set = <K extends keyof Form>(key: K, value: Form[K]) => {
    setF((p) => ({ ...p, [key]: value }));
    setErrors((p) => ({ ...p, [key]: undefined }));
    setFormError(null);
  };

  /** Only what changed, in the shape of the PATCH body. */
  function buildPatch(): CampaignUpdate {
    const patch: CampaignUpdate = {};
    if (f.title.trim() !== base.title) patch.title = f.title.trim();
    if (f.module_code.trim() !== base.module_code) patch.module_code = f.module_code.trim() || null;
    if (f.description.trim() !== base.description) patch.description = f.description.trim();
    if (f.opens_on !== base.opens_on) patch.opens_at = fromDateInput(f.opens_on);
    if (f.closes_on !== base.closes_on) patch.closes_at = fromDateInput(f.closes_on);
    const numeric = ["student_opening_balance", "investor_opening_balance", "investment_cap", "min_distinct_allocations", "funding_threshold", "coach_hourly_limit", "retention_days"] as const;
    for (const k of numeric) if (f[k] !== base[k] && f[k] !== "") (patch as Record<string, unknown>)[k] = Number(f[k]);
    const flags = ["exclude_incomplete_wallets", "anonymised_display", "external_investors_enabled", "show_ranking_to_participants"] as const;
    for (const k of flags) if (f[k] !== base[k]) patch[k] = f[k];
    if (f.funding_visibility !== base.funding_visibility) patch.funding_visibility = f.funding_visibility;
    if (f.backer_visibility !== base.backer_visibility) patch.backer_visibility = f.backer_visibility;
    if (f.data_notice.trim() !== base.data_notice) patch.data_notice = f.data_notice.trim();

    if (f.scoring_mode !== base.scoring_mode) {
      patch.scoring_mode = f.scoring_mode;
      const funding = f.scoring_mode === "separate_prize" ? 0 : f.funding_percent;
      patch.funding_weight = (funding / 100).toFixed(3);
      patch.rubric_weight = ((100 - funding) / 100).toFixed(3);
    } else if (f.scoring_mode === "graded" && f.funding_percent !== base.funding_percent) {
      patch.funding_weight = (f.funding_percent / 100).toFixed(3);
      patch.rubric_weight = ((100 - f.funding_percent) / 100).toFixed(3);
    }
    return patch;
  }

  const patch = buildPatch();
  const changedKeys = Object.keys(patch);
  const dirty = changedKeys.length > 0;

  const save = useMutation({
    mutationFn: (reason?: string) => api.patch<UpdateResult>(`/campaigns/${campaign.id}`, { ...patch, ...(reason ? { reason } : {}) }),
    onSuccess: async (res) => {
      await refresh();
      toast.success("Settings saved.");
      if (res.wallets_updated) toast.message(`${res.wallets_updated} ${res.wallets_updated === 1 ? "wallet was" : "wallets were"} updated to match.`);
      for (const w of res.warnings ?? []) toast.message(w);
    },
    onError: (err) => {
      if (err instanceof ApiError && err.field) {
        const key = FORM_KEY[err.field] ?? (err.field as keyof Form);
        setErrors({ [key]: err.message });
        setFormError(null);
      } else {
        setFormError(errorMessage(err));
      }
    },
  });

  function validate(): boolean {
    const e: typeof errors = {};
    if (!f.title.trim()) e.title = "Give the campaign a title.";
    const range = (k: keyof Form, lo: number, hi: number, msg: string) => {
      const n = Number(f[k]);
      if (String(f[k]).trim() === "" || !Number.isInteger(n) || n < lo || n > hi) e[k] = msg;
    };
    range("student_opening_balance", 0, 10_000_000, "Enter a whole number from 0 to 10,000,000.");
    range("investor_opening_balance", 0, 10_000_000, "Enter a whole number from 0 to 10,000,000.");
    range("investment_cap", 1, 10_000_000, "Enter a whole number of at least 1.");
    range("min_distinct_allocations", 0, 100, "Enter a whole number from 0 to 100.");
    range("coach_hourly_limit", 1, 1000, "Enter a limit from 1 to 1,000.");
    range("retention_days", 30, 3650, "Keep data for between 30 and 3,650 days.");
    if (f.funding_visibility === "hidden_until_threshold") range("funding_threshold", 0, 100000, "Enter a whole number from 0 to 100,000.");
    if (f.opens_on && f.closes_on && f.closes_on <= f.opens_on) e.closes_on = "The closing date must be after the opening date.";
    setErrors(e);
    return Object.keys(e).length === 0;
  }

  async function submit() {
    if (!dirty || !validate()) return;
    let reason: string | undefined;
    if (manage?.reason_required && !draft) {
      const res = await confirm({
        title: "Save these changes?",
        message: (
          <div className="space-y-2">
            <p>You are changing: {changedKeys.map((k) => LABELS[k] ?? k).filter((v, i, a) => a.indexOf(v) === i).join(", ")}.</p>
            <p>Participants are told about changes that affect them. Every change is saved in the audit trail with your reason.</p>
          </div>
        ),
        confirmLabel: "Save changes",
        requireReason: { label: "Reason for the change", placeholder: "For example: extended the deadline after the public holiday" },
      });
      if (!res.confirmed) return;
      reason = res.reason;
    }
    save.mutate(reason);
  }

  const disabled = (key: string) => readOnly || locked(key);
  const moneyLock = (manage?.locks ?? []).find((l) => l.fields.includes("investment_cap"));
  const weightNote = manage?.funding_weight_note;

  return (
    <Card>
      <CardBody className="space-y-0">
        {readOnly && <Notice tone="info" title="This campaign is archived" className="mb-5">Archived campaigns are a read-only record, so settings cannot be changed.</Notice>}
        {!readOnly && !draft && (
          <Notice tone="info" className="mb-5" title="Changes need a reason">
            This campaign has left draft. When you save, you will be asked why. The reason, the old value and the new value go into the audit trail.
          </Notice>
        )}

        <Group title="Details" description="What students and investors see at the top of the campaign.">
          <Field label="Title" required error={errors.title} htmlFor="s-title">
            <Input id="s-title" value={f.title} onChange={(e) => set("title", e.target.value)} invalid={!!errors.title} disabled={readOnly} />
          </Field>
          <Field label="Module code" htmlFor="s-code" error={errors.module_code}>
            <Input id="s-code" value={f.module_code} onChange={(e) => set("module_code", e.target.value)} disabled={readOnly} className="max-w-[220px]" />
          </Field>
          <Field label="Description" htmlFor="s-desc" error={errors.description}>
            <Textarea id="s-desc" rows={4} value={f.description} onChange={(e) => set("description", e.target.value)} disabled={readOnly} />
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Opens" htmlFor="s-open" error={errors.opens_on}>
              <Input id="s-open" type="date" value={f.opens_on} onChange={(e) => set("opens_on", e.target.value)} disabled={readOnly} />
            </Field>
            <Field label="Closes" htmlFor="s-close" error={errors.closes_on} hint="The planned deadline. You still close the campaign yourself.">
              <Input id="s-close" type="date" value={f.closes_on} onChange={(e) => set("closes_on", e.target.value)} disabled={readOnly} invalid={!!errors.closes_on} />
            </Field>
          </div>
        </Group>

        <Group title="Funding rules" description="Every wallet plays by the same rules, so these are fixed once the investment window opens.">
          {moneyLock && (
            <Notice tone="warning" icon={Lock} title="Money rules are locked">
              {moneyLock.reason}
            </Notice>
          )}
          <div className="grid gap-5 sm:grid-cols-2">
            <NumberField id="s-sb" label="Student balance" prefix="V$" value={f.student_opening_balance} onChange={(v) => set("student_opening_balance", v)} error={errors.student_opening_balance} disabled={disabled("student_opening_balance")} />
            <NumberField id="s-ib" label="Investor balance" prefix="V$" value={f.investor_opening_balance} onChange={(v) => set("investor_opening_balance", v)} error={errors.investor_opening_balance} disabled={disabled("investor_opening_balance")} />
            <NumberField id="s-cap" label="Cap per team" prefix="V$" value={f.investment_cap} onChange={(v) => set("investment_cap", v)} error={errors.investment_cap} disabled={disabled("investment_cap")} hint="The most one person can put into one team." />
            <NumberField id="s-min" label="Teams to back at least" value={f.min_distinct_allocations} onChange={(v) => set("min_distinct_allocations", v)} error={errors.min_distinct_allocations} disabled={disabled("min_distinct_allocations")} max={100} />
          </div>
          <Switch checked={f.exclude_incomplete_wallets} onCheckedChange={(v) => set("exclude_incomplete_wallets", v)} disabled={disabled("exclude_incomplete_wallets")} label="Leave out incomplete wallets" description="Money from wallets that did not back enough teams does not count towards scoring." />
        </Group>

        <Group title="Scoring" description="How funding counts towards the final score.">
          <ChoiceList label="Scoring mode" value={f.scoring_mode} onChange={(v) => set("scoring_mode", v)} options={SCORING_MODES} disabled={disabled("scoring_mode")} />
          {f.scoring_mode === "graded" && (
            <div className="space-y-2 rounded-[var(--r)] border border-line bg-surface-2 p-4">
              <div className="flex items-baseline justify-between gap-3">
                <label htmlFor="s-fw" className="text-[13px] font-medium">Funding weight</label>
                <span className="num text-[13px] text-fg-muted">Rubric {100 - f.funding_percent}% · Funding {f.funding_percent}%</span>
              </div>
              <input id="s-fw" type="range" min={0} max={50} step={5} value={f.funding_percent} disabled={disabled("funding_weight")} onChange={(e) => set("funding_percent", Number(e.target.value))} className="w-full" style={{ accentColor: "var(--primary)" }} />
              {errors.funding_percent && <p className="text-[12.5px] font-medium text-danger" role="alert">{errors.funding_percent}</p>}
            </div>
          )}
          {(weightNote || (f.scoring_mode === "graded" && f.funding_percent > 10)) && (
            <Notice tone="warning" title="Above the usual range">
              {weightNote ?? "In the project survey, 56.0% of students wanted funding kept outside the grade, and 4 of 7 lecturers chose a funding weight of 10% or less. Separate prize mode keeps funding out of the grade."}
            </Notice>
          )}
        </Group>

        <Group title="Visibility and privacy" description="Who can see funding totals and backers.">
          <div className="space-y-2">
            <div className="text-[13px] font-medium">Funding totals</div>
            <ChoiceList label="Funding totals" value={f.funding_visibility} onChange={(v) => set("funding_visibility", v)} options={FUNDING_VISIBILITY} disabled={disabled("funding_visibility")} />
            {f.funding_visibility === "hidden_until_threshold" && (
              <NumberField id="s-thr" label="Investments before totals show" value={f.funding_threshold} onChange={(v) => set("funding_threshold", v)} error={errors.funding_threshold} disabled={disabled("funding_threshold")} max={100000} />
            )}
          </div>
          <div className="space-y-2">
            <div className="text-[13px] font-medium">Who can see backers</div>
            <ChoiceList label="Backer visibility" value={f.backer_visibility} onChange={(v) => set("backer_visibility", v)} options={BACKER_VISIBILITY} disabled={disabled("backer_visibility")} />
          </div>
          <div className="space-y-4 border-t border-line pt-4">
            <Switch checked={f.anonymised_display} onCheckedChange={(v) => set("anonymised_display", v)} disabled={disabled("anonymised_display")} label="Show teams by code" description="Pitch cards show Team T04 instead of names and members." />
            <Switch checked={f.external_investors_enabled} onCheckedChange={(v) => set("external_investors_enabled", v)} disabled={disabled("external_investors_enabled")} label="Allow external investors" description="Lets you invite alumni and industry guests on the Investors tab." />
            <Switch checked={f.show_ranking_to_participants} onCheckedChange={(v) => set("show_ranking_to_participants", v)} disabled={disabled("show_ranking_to_participants")} label="Show the ranking after publication" description="Students see where their team placed once you publish." />
          </div>
        </Group>

        <Group title="Coach and data" description="Limits on the Pitch Coach and how long data is kept.">
          <div className="grid gap-5 sm:grid-cols-2">
            <NumberField id="s-coach" label="Coach requests per hour" value={f.coach_hourly_limit} onChange={(v) => set("coach_hourly_limit", v)} error={errors.coach_hourly_limit} disabled={disabled("coach_hourly_limit")} max={1000} hint="Per team." />
            <NumberField id="s-ret" label="Keep data for" suffix="days" value={f.retention_days} onChange={(v) => set("retention_days", v)} error={errors.retention_days} disabled={disabled("retention_days")} max={3650} hint="Counted from the day you archive." />
          </div>
          <Field label="Data notice" htmlFor="s-notice" error={errors.data_notice} hint="Participants accept this notice. If you change it, everyone is asked to accept it again.">
            <Textarea id="s-notice" rows={7} value={f.data_notice} onChange={(e) => set("data_notice", e.target.value)} disabled={disabled("data_notice")} />
          </Field>
        </Group>
      </CardBody>
      {!readOnly && (
        <CardFooter className="sticky bottom-0 justify-between">
          <span className="text-[13px] text-fg-muted" aria-live="polite">
            {dirty ? `${changedKeys.length} unsaved ${changedKeys.length === 1 ? "change" : "changes"}` : "No changes yet"}
          </span>
          <div className="flex items-center gap-2">
            {formError && <span className="text-[12.5px] font-medium text-danger" role="alert">{formError}</span>}
            <Button variant="ghost" disabled={!dirty || save.isPending} onClick={() => { setF(base); setErrors({}); setFormError(null); }}>
              Discard
            </Button>
            <Button onClick={submit} loading={save.isPending} disabled={!dirty}>
              Save changes
            </Button>
          </div>
        </CardFooter>
      )}
    </Card>
  );
}
