"use client";

import { Info, Pencil } from "lucide-react";
import type { ReactNode } from "react";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { KeyValue, Meter } from "@/components/ui/data";
import { Field, Input, Switch, Textarea } from "@/components/ui/field";
import { Notice } from "@/components/ui/feedback";
import { Split } from "@/components/ui/page";
import { Button } from "@/components/ui/button";
import { money, num } from "@/lib/format";
import {
  BACKER_VISIBILITY,
  FUNDING_VISIBILITY,
  labelOf,
  noticePreview,
  SCORING_MODES,
  type BackerVisibility,
  type FundingVisibility,
} from "@/lib/queries/campaign";
import { cn } from "@/lib/utils";
import { weights, type Errors, type WizardForm, type WizardStepKey } from "./wizard-model";

export type StepProps = {
  f: WizardForm;
  set: <K extends keyof WizardForm>(key: K, value: WizardForm[K]) => void;
  errors: Errors;
};

/* ----------------------------------------------------------------------------- shared bits */

function Help({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader title={title} icon={<Info className="size-4 text-fg-subtle" aria-hidden />} />
      <CardBody className="space-y-2 text-[13px] leading-relaxed text-fg-muted">{children}</CardBody>
    </Card>
  );
}

function Panel({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader title={title} description={description} />
      <CardBody className="space-y-5">{children}</CardBody>
    </Card>
  );
}

export function NumberField({
  id,
  label,
  hint,
  value,
  onChange,
  error,
  prefix,
  suffix,
  max,
  disabled,
}: {
  id: string;
  label: string;
  hint?: ReactNode;
  value: string;
  onChange: (v: string) => void;
  error?: string;
  prefix?: string;
  suffix?: string;
  max?: number;
  disabled?: boolean;
}) {
  return (
    <Field label={label} hint={hint} error={error} htmlFor={id}>
      <Input
        id={id}
        inputMode="numeric"
        value={value}
        onChange={(e) => onChange(e.target.value.replace(/[^\d]/g, "").slice(0, String(max ?? 99999999).length))}
        invalid={!!error}
        disabled={disabled}
        className="num max-w-[220px]"
        leading={prefix ? <span className="text-[13px]">{prefix}</span> : undefined}
        trailing={suffix ? <span className="pr-2 text-[12.5px] text-fg-subtle">{suffix}</span> : undefined}
        aria-describedby={error ? `${id}-error` : hint ? `${id}-hint` : undefined}
      />
    </Field>
  );
}

/** A list of exclusive options, each with a one-line explanation. */
export function ChoiceList<T extends string>({
  label,
  value,
  onChange,
  options,
  disabled,
}: {
  label: string;
  value: T;
  onChange: (v: T) => void;
  options: { value: T; label: string; hint: string }[];
  disabled?: boolean;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="grid gap-2">
      {options.map((o) => {
        const on = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={on}
            disabled={disabled}
            onClick={() => onChange(o.value)}
            className={cn(
              "flex items-start gap-3 rounded-[var(--r)] border px-3.5 py-3 text-left transition-colors disabled:opacity-60",
              on ? "border-primary bg-primary-soft" : "border-line bg-surface hover:bg-surface-2",
            )}
          >
            <span
              className={cn("mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border", on ? "border-primary" : "border-line-strong")}
              aria-hidden
            >
              {on && <span className="size-2 rounded-full bg-primary" />}
            </span>
            <span className="min-w-0">
              <span className="block text-[13.5px] font-medium text-fg">{o.label}</span>
              <span className="mt-0.5 block text-[12.5px] leading-snug text-fg-muted">{o.hint}</span>
            </span>
          </button>
        );
      })}
    </div>
  );
}

/* ----------------------------------------------------------------------------- 1. details */

export function DetailsStep({ f, set, errors }: StepProps) {
  return (
    <Split
      main={
        <Panel title="Campaign details" description="Students and investors see the title and description on their pages.">
          <Field label="Campaign title" required error={errors.title} htmlFor="c-title">
            <Input id="c-title" value={f.title} onChange={(e) => set("title", e.target.value)} invalid={!!errors.title} placeholder="ENT302 Venture Lab" autoComplete="off" />
          </Field>
          <Field label="Module code" hint="Optional. For example ENT302." error={errors.module_code} htmlFor="c-code">
            <Input id="c-code" value={f.module_code} onChange={(e) => set("module_code", e.target.value)} invalid={!!errors.module_code} className="max-w-[220px]" />
          </Field>
          <Field label="What are students pitching?" hint="One or two sentences. Students read this in their project room." error={errors.description} htmlFor="c-desc">
            <Textarea id="c-desc" rows={4} value={f.description} onChange={(e) => set("description", e.target.value)} invalid={!!errors.description} />
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Opens" htmlFor="c-open" error={errors.opens_on}>
              <Input id="c-open" type="date" value={f.opens_on} onChange={(e) => set("opens_on", e.target.value)} invalid={!!errors.opens_on} />
            </Field>
            <Field label="Closes" htmlFor="c-close" error={errors.closes_on} hint="The planned deadline. You still close the campaign yourself.">
              <Input id="c-close" type="date" value={f.closes_on} onChange={(e) => set("closes_on", e.target.value)} invalid={!!errors.closes_on} />
            </Field>
          </div>
        </Panel>
      }
      aside={
        <Help title="Before you start">
          <p>The campaign begins as a draft. Nobody but you can see it until you open it.</p>
          <p>Next you will set the funding rules, choose how funding affects scoring and decide what students can see.</p>
          <p>You add the rubric, teams and investors after creating the campaign.</p>
        </Help>
      }
    />
  );
}

/* ----------------------------------------------------------------------------- 2. funding rules */

export function FundingStep({ f, set, errors }: StepProps) {
  const balance = Number(f.student_opening_balance) || 0;
  const cap = Number(f.investment_cap) || 0;
  const minTeams = cap > 0 ? Math.ceil(balance / cap) : 0;
  return (
    <Split
      main={
        <Panel title="Funding rules" description="Every student and investor gets a wallet of virtual dollars. These rules cannot change once the investment window opens.">
          <div className="grid gap-5 sm:grid-cols-2">
            <NumberField id="c-sb" label="Student balance" prefix="V$" value={f.student_opening_balance} onChange={(v) => set("student_opening_balance", v)} error={errors.student_opening_balance} hint="Each student starts with this much." />
            <NumberField id="c-ib" label="Investor balance" prefix="V$" value={f.investor_opening_balance} onChange={(v) => set("investor_opening_balance", v)} error={errors.investor_opening_balance} hint="Alumni and industry guests start with this much." />
            <NumberField id="c-cap" label="Cap per team" prefix="V$" value={f.investment_cap} onChange={(v) => set("investment_cap", v)} error={errors.investment_cap} hint="The most one person can put into a single team." />
            <NumberField id="c-min" label="Teams to back at least" value={f.min_distinct_allocations} onChange={(v) => set("min_distinct_allocations", v)} error={errors.min_distinct_allocations} max={100} hint="A wallet counts as complete after backing this many different teams." />
          </div>
          <Switch
            checked={f.exclude_incomplete_wallets}
            onCheckedChange={(v) => set("exclude_incomplete_wallets", v)}
            label="Leave out incomplete wallets"
            description="Money from wallets that did not back enough teams does not count towards the funding signal in scoring."
          />
        </Panel>
      }
      aside={
        <Help title="What this means">
          <p>
            With a cap of <span className="num font-medium text-fg">{money(cap)}</span> and a balance of{" "}
            <span className="num font-medium text-fg">{money(balance)}</span>, a student must back at least{" "}
            <span className="num font-medium text-fg">{num(minTeams)}</span> {minTeams === 1 ? "team" : "teams"} to spend everything.
          </p>
          <p>A lower cap spreads money across more teams. A single backer then cannot decide the result.</p>
          {cap > balance && balance > 0 && <Notice tone="warning">The cap is higher than the student balance, so it will never apply to students.</Notice>}
        </Help>
      }
    />
  );
}

/* ----------------------------------------------------------------------------- 3. scoring */

export function ScoringStep({ f, set }: StepProps) {
  const w = weights(f);
  const graded = f.scoring_mode === "graded";
  return (
    <Split
      main={
        <Panel title="Scoring" description="Choose whether funding is part of the grade or a prize of its own.">
          <ChoiceList
            label="Scoring mode"
            value={f.scoring_mode}
            onChange={(v) => set("scoring_mode", v)}
            options={SCORING_MODES}
          />
          {graded ? (
            <div className="space-y-3 rounded-[var(--r)] border border-line bg-surface-2 p-4">
              <div className="flex items-baseline justify-between gap-3">
                <label htmlFor="c-fw" className="text-[13px] font-medium">Funding weight</label>
                <span className="num text-[13px] text-fg-muted">
                  Rubric {Math.round(Number(w.rubric) * 100)}% · Funding {f.funding_percent}%
                </span>
              </div>
              <input
                id="c-fw"
                type="range"
                min={0}
                max={50}
                step={5}
                value={f.funding_percent}
                onChange={(e) => set("funding_percent", Number(e.target.value))}
                className="w-full"
                style={{ accentColor: "var(--primary)" }}
                aria-valuetext={`${f.funding_percent} percent funding, ${100 - f.funding_percent} percent rubric`}
              />
              <div className="flex justify-between text-[11.5px] text-fg-subtle" aria-hidden>
                <span>0%</span>
                <span>10% (suggested)</span>
                <span>50%</span>
              </div>
              {f.funding_percent > 10 && (
                <Notice tone="warning" title="Above the usual range">
                  Most lecturers in the survey chose 10% or less. A higher funding weight lets popularity count for more than the quality of the work.
                </Notice>
              )}
            </div>
          ) : (
            <Notice tone="info" title="Funding stays outside the grade">
              The rubric decides the score. The team with the most funding wins a separate funding prize.
            </Notice>
          )}
        </Panel>
      }
      aside={<SurveyEvidence />}
    />
  );
}

function SurveyEvidence() {
  return (
    <Card>
      <CardHeader title="What the survey found" description="Project survey of students and lecturers" />
      <CardBody className="space-y-5">
        <div>
          <div className="flex items-baseline justify-between">
            <span className="num text-[22px] font-semibold">56.0%</span>
            <span className="text-[12.5px] text-fg-muted">of students</span>
          </div>
          <Meter value={56} max={100} tone="primary" size="sm" label="Students who want funding outside the grade" className="mt-2" />
          <p className="mt-2 text-[13px] text-fg-muted">want funding kept outside the grade.</p>
        </div>
        <div>
          <div className="flex items-baseline justify-between">
            <span className="num text-[22px] font-semibold">4 of 7</span>
            <span className="text-[12.5px] text-fg-muted">of lecturers</span>
          </div>
          <Meter value={4} max={7} tone="primary" size="sm" label="Lecturers who chose 10% or less" className="mt-2" />
          <p className="mt-2 text-[13px] text-fg-muted">chose a funding weight of 10% or less.</p>
        </div>
        <p className="border-t border-line pt-3 text-[12.5px] leading-relaxed text-fg-subtle">
          That is why the default is a 90% rubric and 10% funding. Separate prize goes further and keeps funding out of the grade completely.
        </p>
      </CardBody>
    </Card>
  );
}

/* ----------------------------------------------------------------------------- 4. visibility */

export function VisibilityStep({ f, set, errors }: StepProps) {
  return (
    <Split
      main={
        <Panel title="Visibility and privacy" description="These choices protect early backers from being copied and protect teams from being judged on popularity.">
          <div className="space-y-2">
            <div className="text-[13px] font-medium">Funding totals</div>
            <ChoiceList label="Funding totals" value={f.funding_visibility} onChange={(v: FundingVisibility) => set("funding_visibility", v)} options={FUNDING_VISIBILITY} />
            {f.funding_visibility === "hidden_until_threshold" && (
              <NumberField
                id="c-thr"
                label="Investments before totals show"
                value={f.funding_threshold}
                onChange={(v) => set("funding_threshold", v)}
                error={errors.funding_threshold}
                max={100000}
                hint="Totals appear after this many investments have been placed."
              />
            )}
          </div>
          <div className="space-y-2">
            <div className="text-[13px] font-medium">Who can see backers</div>
            <ChoiceList label="Backer visibility" value={f.backer_visibility} onChange={(v: BackerVisibility) => set("backer_visibility", v)} options={BACKER_VISIBILITY} />
          </div>
          <div className="space-y-4 border-t border-line pt-5">
            <Switch checked={f.anonymised_display} onCheckedChange={(v) => set("anonymised_display", v)} label="Show teams by code" description="Pitch cards show Team T04 instead of team names and members, so backing is based on the idea." />
            <Switch checked={f.external_investors_enabled} onCheckedChange={(v) => set("external_investors_enabled", v)} label="Allow external investors" description="You can invite alumni and industry guests with their own wallets." />
            <Switch checked={f.show_ranking_to_participants} onCheckedChange={(v) => set("show_ranking_to_participants", v)} label="Show the ranking after publication" description="Once you publish, students see where their team placed. Never while the campaign runs." />
          </div>
        </Panel>
      }
      aside={
        <Help title="Good to know">
          <p>Nobody sees a leaderboard while funding is open. Teams see their own totals only if you choose live totals.</p>
          <p>You can change these settings later. After the campaign leaves draft, every change asks for a reason and is written to the audit trail.</p>
        </Help>
      }
    />
  );
}

/* ----------------------------------------------------------------------------- 5. data notice */

export function NoticeStep({ f, set, errors, lecturer }: StepProps & { lecturer: string }) {
  const preview = noticePreview(f.title.trim(), lecturer, Number(f.retention_days) || 365);
  return (
    <Split
      main={
        <Panel title="Data notice and retention" description="Every participant reads and accepts this notice before using the campaign.">
          <div className="grid gap-5 sm:grid-cols-2">
            <NumberField id="c-ret" label="Keep data for" suffix="days" value={f.retention_days} onChange={(v) => set("retention_days", v)} error={errors.retention_days} max={3650} hint="Counted from the day you archive the campaign." />
            <NumberField id="c-coach" label="Coach requests per hour" value={f.coach_hourly_limit} onChange={(v) => set("coach_hourly_limit", v)} error={errors.coach_hourly_limit} max={1000} hint="Per team. Stops the Pitch Coach being used as a writing service." />
          </div>
          <Switch checked={f.custom_notice} onCheckedChange={(v) => set("custom_notice", v)} label="Write my own notice" description="Leave this off to use the standard notice, which explains what is collected and how the AI is used." />
          {f.custom_notice && (
            <Field label="Your notice" error={errors.data_notice} htmlFor="c-notice">
              <Textarea id="c-notice" rows={7} value={f.data_notice} onChange={(e) => set("data_notice", e.target.value)} invalid={!!errors.data_notice} />
            </Field>
          )}
        </Panel>
      }
      aside={
        <Card>
          <CardHeader title="What participants will read" description={f.custom_notice ? "Your own text" : "The standard notice"} />
          <CardBody>
            <p className="max-h-[360px] overflow-y-auto text-[13px] leading-relaxed text-fg-muted">
              {f.custom_notice ? f.data_notice || "Start typing to see your notice here." : preview}
            </p>
          </CardBody>
        </Card>
      }
    />
  );
}

/* ----------------------------------------------------------------------------- 6. review */

function ReviewSection({ title, step, items, onEdit }: { title: string; step: WizardStepKey; items: { label: string; value: ReactNode }[]; onEdit: (s: WizardStepKey) => void }) {
  return (
    <Card>
      <CardHeader
        title={title}
        actions={
          <Button size="sm" variant="ghost" icon={<Pencil />} onClick={() => onEdit(step)}>
            Edit<span className="sr-only"> {title}</span>
          </Button>
        }
      />
      <CardBody>
        <KeyValue items={items} dense />
      </CardBody>
    </Card>
  );
}

export function ReviewStep({ f, onEdit, lecturer }: { f: WizardForm; onEdit: (s: WizardStepKey) => void; lecturer: string }) {
  const w = weights(f);
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <ReviewSection
        onEdit={onEdit}
        title="Details"
        step="details"
        items={[
          { label: "Title", value: f.title || "—" },
          { label: "Module code", value: f.module_code || "None" },
          { label: "Opens", value: f.opens_on || "Not set" },
          { label: "Closes", value: f.closes_on || "Not set" },
          { label: "Description", value: f.description || "None" },
        ]}
      />
      <ReviewSection
        onEdit={onEdit}
        title="Funding rules"
        step="funding"
        items={[
          { label: "Student balance", value: <span className="num">{money(Number(f.student_opening_balance))}</span> },
          { label: "Investor balance", value: <span className="num">{money(Number(f.investor_opening_balance))}</span> },
          { label: "Cap per team", value: <span className="num">{money(Number(f.investment_cap))}</span> },
          { label: "Teams to back at least", value: <span className="num">{f.min_distinct_allocations}</span> },
          { label: "Incomplete wallets", value: f.exclude_incomplete_wallets ? "Left out of scoring" : "Counted" },
        ]}
      />
      <ReviewSection
        onEdit={onEdit}
        title="Scoring"
        step="scoring"
        items={[
          { label: "Mode", value: labelOf(SCORING_MODES, f.scoring_mode) },
          { label: "Rubric weight", value: <span className="num">{Math.round(Number(w.rubric) * 100)}%</span> },
          { label: "Funding weight", value: <span className="num">{Math.round(Number(w.funding) * 100)}%</span> },
        ]}
      />
      <ReviewSection
        onEdit={onEdit}
        title="Visibility and privacy"
        step="visibility"
        items={[
          { label: "Funding totals", value: labelOf(FUNDING_VISIBILITY, f.funding_visibility) },
          { label: "Backers visible to", value: labelOf(BACKER_VISIBILITY, f.backer_visibility) },
          { label: "Teams shown by code", value: f.anonymised_display ? "Yes" : "No" },
          { label: "External investors", value: f.external_investors_enabled ? "Allowed" : "Not allowed" },
          { label: "Ranking after publication", value: f.show_ranking_to_participants ? "Shown" : "Hidden" },
        ]}
      />
      <div className="lg:col-span-2">
        <ReviewSection
        onEdit={onEdit}
          title="Data notice and retention"
          step="notice"
          items={[
            { label: "Retention", value: <span className="num">{f.retention_days} days after archiving</span> },
            { label: "Coach limit", value: <span className="num">{f.coach_hourly_limit} requests an hour per team</span> },
            {
              label: "Notice",
              value: (
                <span className="text-fg-muted">
                  {f.custom_notice ? f.data_notice : noticePreview(f.title.trim(), lecturer, Number(f.retention_days) || 365)}
                </span>
              ),
            },
          ]}
        />
      </div>
    </div>
  );
}
