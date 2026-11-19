"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BookOpenCheck, Download, FileText, RefreshCw, ScrollText, ShieldCheck, Upload } from "lucide-react";
import { useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardFooter, CardHeader, IconTile } from "@/components/ui/card";
import { Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { useConfirm } from "@/components/ui/dialog";
import { EmptyState, Notice } from "@/components/ui/feedback";
import { Input, Textarea } from "@/components/ui/field";
import { QuoteBlock } from "@/components/ui/quote";
import { api, errorMessage } from "@/lib/api";
import { date, num } from "@/lib/format";
import { campaignKeys, useBrief, useRefreshCampaign, useRubric, type BriefView, type CampaignDetail, type CriterionOut, type LevelBand, type RubricView } from "@/lib/queries/campaign";
import { cn } from "@/lib/utils";
import { PanelSkeleton, QueryError } from "./common";

const ACCEPT = ".pdf,.docx,.txt,.md";

type Issue = { code: string | null; kind: string; message: string };

function FilePicker({ label, onPick, loading, disabled, variant = "secondary", icon }: { label: string; onPick: (f: File) => void; loading?: boolean; disabled?: boolean; variant?: "primary" | "secondary"; icon?: ReactNode }) {
  const ref = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        ref={ref}
        type="file"
        accept={ACCEPT}
        className="sr-only"
        tabIndex={-1}
        aria-label={label}
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) onPick(file);
        }}
      />
      <Button size="sm" variant={variant} icon={icon ?? <Upload />} loading={loading} disabled={disabled} onClick={() => ref.current?.click()}>
        {label}
      </Button>
    </>
  );
}

export function RubricTab({ campaign }: { campaign: CampaignDetail }) {
  return (
    <div className="space-y-5">
      <Notice tone="ai" title="Retrieval, not memory">
        The AI Judge does not mark from what it remembers. Every score must quote the confirmed rubric wording and the team&apos;s own proposal, taken from the stored text.
        A score without a quote that can be checked is held back and sent to you.
      </Notice>
      <RubricCard campaignId={campaign.id} />
      <BriefCard campaignId={campaign.id} />
    </div>
  );
}

/* ----------------------------------------------------------------------------- rubric */

function RubricCard({ campaignId }: { campaignId: string }) {
  const q = useRubric(campaignId);
  const qc = useQueryClient();
  const refresh = useRefreshCampaign(campaignId);
  const confirm = useConfirm();
  const [dirty, setDirty] = useState(false);

  // The rubric decides whether the campaign can open, so refresh the whole campaign, not only this card.
  const put = (view: RubricView) => {
    qc.setQueryData(campaignKeys.rubric(campaignId), view);
    void refresh();
  };

  const upload = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api.upload<RubricView>(`/campaigns/${campaignId}/rubric`, form);
    },
    onSuccess: (v) => {
      put(v);
      setDirty(false);
      toast.success("Rubric uploaded. Check the criteria below, then confirm.");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const reparse = useMutation({
    mutationFn: () => api.post<RubricView>(`/campaigns/${campaignId}/rubric/reparse`),
    onSuccess: (v) => {
      put(v);
      setDirty(false);
      toast.success("The rubric was read again.");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const confirmRubric = useMutation({
    mutationFn: () => api.post<RubricView>(`/campaigns/${campaignId}/rubric/confirm`),
    onSuccess: (v) => {
      put(v);
      toast.success("Rubric confirmed. The AI Judge will mark against this wording.");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (q.isPending) return <PanelSkeleton rows={4} />;
  if (q.isError) return <QueryError error={q.error} onRetry={() => q.refetch()} />;
  const { rubric, can_edit } = q.data;

  async function pickRubric(file: File) {
    if (rubric?.status === "confirmed") {
      const { confirmed } = await confirm({
        title: "Replace the confirmed rubric?",
        message: `${file.name} becomes a new version. You must check and confirm it again before the AI Judge can use it.`,
        confirmLabel: "Replace rubric",
      });
      if (!confirmed) return;
    }
    upload.mutate(file);
  }

  async function askReparse() {
    const { confirmed } = await confirm({
      title: "Read the rubric again with AI?",
      message: "The rubric text is sent to the AI model set up by your university. Any edits you have not confirmed are replaced by the new reading.",
      confirmLabel: "Read again",
    });
    if (confirmed) reparse.mutate();
  }

  async function askConfirm() {
    const issues = ((rubric?.quality_report?.issues as Issue[] | undefined) ?? []).length;
    const { confirmed } = await confirm({
      title: "Confirm this rubric?",
      message: (
        <div className="space-y-2">
          <p>The criteria and their wording are frozen as the text the AI Judge, the Pitch Coach and students all use. Students see the criteria from now on.</p>
          {issues > 0 && <p>There {issues === 1 ? "is 1 point" : `are ${issues} points`} to review above. You can still confirm.</p>}
        </div>
      ),
      confirmLabel: "Confirm rubric",
    });
    if (confirmed) confirmRubric.mutate();
  }

  const busy = upload.isPending || reparse.isPending || confirmRubric.isPending;

  if (!rubric) {
    return (
      <Card>
        <CardHeader title="Marking rubric" icon={<IconTile tone="primary"><ScrollText /></IconTile>} />
        <EmptyState
          icon={ScrollText}
          title="Upload your marking rubric"
          action={can_edit ? <FilePicker label="Upload rubric" variant="primary" onPick={pickRubric} loading={upload.isPending} /> : undefined}
        >
          Use a PDF, Word, text or Markdown file. PitchFund reads the criteria and you check them before anything is used.
          {!can_edit && " The rubric can no longer be changed in this stage."}
        </EmptyState>
      </Card>
    );
  }

  const report = (rubric.quality_report ?? {}) as { issues?: Issue[]; parse_warnings?: string[]; extract_warnings?: string[]; hidden_text_removed?: number; parse_quality?: string | null };
  const issues = report.issues ?? [];
  const warnings = [...(report.parse_warnings ?? []), ...(report.extract_warnings ?? [])];
  const isConfirmed = rubric.status === "confirmed";
  const editable = can_edit && !isConfirmed;

  return (
    <Card>
      <CardHeader
        title="Marking rubric"
        icon={<IconTile tone="primary"><ScrollText /></IconTile>}
        description={
          <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
            <span>Version {rubric.version_no}</span>
            <span aria-hidden>·</span>
            <span>{rubric.source_filename ?? "Typed in"}</span>
            <span aria-hidden>·</span>
            <span>Uploaded {date(rubric.uploaded_at)}</span>
          </span>
        }
        actions={
          <>
            {isConfirmed ? <Badge tone="success" icon={<ShieldCheck />}>Confirmed {date(rubric.confirmed_at)}</Badge> : <Badge tone="warning">Needs your check</Badge>}
            <Badge tone={rubric.parse_method === "heuristic" ? "neutral" : "ai"} title="How the criteria were read from the file.">
              {rubric.parse_method === "heuristic" ? "Read by rules" : "Read with AI"}
            </Badge>
          </>
        }
      />
      <CardBody className="space-y-4">
        {!isConfirmed && !can_edit && (
          <Notice tone="warning" title="This version was never confirmed">
            {rubric.version_no > 1
              ? "The AI Judge and the Pitch Coach use the earlier confirmed version. This draft cannot be changed at this stage."
              : "This draft cannot be changed at this stage."}
          </Notice>
        )}
        {editable && rubric.version_no > 1 && q.data.campaign_status === "open" && (
          <Notice tone="info" title="This new version is not in force yet">
            Until you confirm it, the AI Judge and the Pitch Coach use the earlier confirmed version. Confirm it before you start the investment window.
          </Notice>
        )}
        {report.hidden_text_removed ? (
          <Notice tone="warning" title="Hidden text was removed">
            {num(report.hidden_text_removed)} characters of hidden text were removed from this file before it was read.
          </Notice>
        ) : null}
        {report.parse_quality === "low" && (
          <Notice tone="warning" title="The file was hard to read">
            Check each criterion against your original document, or read the file again with AI.
          </Notice>
        )}
        {issues.map((i, idx) => (
          <Notice key={`${i.kind}-${i.code}-${idx}`} tone="warning" title={i.code ? `Criterion ${i.code}` : "Check the rubric"}>
            {i.message}
          </Notice>
        ))}
        {warnings.map((w) => (
          <Notice key={w} tone="info">
            {w}
          </Notice>
        ))}
        {upload.isError && <Notice tone="danger" title="The upload failed">{errorMessage(upload.error)}</Notice>}
        {reparse.isError && <Notice tone="danger" title="We could not read the rubric again">{errorMessage(reparse.error)}</Notice>}
        {reparse.isPending && <p className="text-[13px] text-fg-muted" aria-live="polite">Reading the rubric. This can take up to a minute.</p>}

        <CriteriaEditor key={`${rubric.id}-${rubric.confirmed_at ?? "draft"}-${rubric.criteria.map((c) => `${c.id}${c.title}${c.max_score}${c.weight}${c.descriptor.length}`).join("|")}`} campaignId={campaignId} criteria={rubric.criteria} editable={editable} onDirty={setDirty} onSaved={put} />
      </CardBody>
      <CardFooter className="justify-between">
        <div className="flex flex-wrap items-center gap-2">
          {rubric.download_url && (
            <Button asChild size="sm" variant="ghost" icon={<Download />}>
              <a href={rubric.download_url} download>Download original</a>
            </Button>
          )}
        </div>
        {can_edit && (
          <div className="flex flex-wrap items-center gap-2">
            <FilePicker label="Replace file" onPick={pickRubric} loading={upload.isPending} disabled={busy} />
            <Button size="sm" variant="secondary" icon={<RefreshCw />} onClick={askReparse} loading={reparse.isPending} disabled={busy}>
              Read again with AI
            </Button>
            {!isConfirmed && (
              <Button size="sm" onClick={askConfirm} loading={confirmRubric.isPending} disabled={busy || dirty} title={dirty ? "Save your changes first." : undefined}>
                {dirty ? "Save changes to confirm" : "Confirm rubric"}
              </Button>
            )}
          </div>
        )}
      </CardFooter>
    </Card>
  );
}

type Draft = { id: string; code: string; title: string; descriptor: string; max: string; weight: string; levels: LevelBand[] };

const toPercent = (w: number) => String(Math.round(w * 10000) / 100);

function CriteriaEditor({ campaignId, criteria, editable, onDirty, onSaved }: { campaignId: string; criteria: CriterionOut[]; editable: boolean; onDirty: (d: boolean) => void; onSaved: (v: RubricView) => void }) {
  const initial: Draft[] = criteria.map((c) => ({ id: c.id, code: c.code, title: c.title, descriptor: c.descriptor, max: String(c.max_score), weight: toPercent(c.weight), levels: c.levels }));
  const [rows, setRows] = useState<Draft[]>(initial);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [open, setOpen] = useState<string | null>(null);

  const dirty = JSON.stringify(rows) !== JSON.stringify(initial);
  const total = rows.reduce((n, r) => n + (Number(r.weight) || 0), 0);
  const totalOk = Math.abs(total - 100) < 0.01;

  const update = (id: string, patch: Partial<Draft>) => {
    setRows((prev) => prev.map((r) => (r.id === id ? { ...r, ...patch } : r)));
    setErrors((p) => ({ ...p, [id]: "" }));
    onDirty(true);
  };

  const save = useMutation({
    mutationFn: () =>
      api.put<RubricView>(`/campaigns/${campaignId}/rubric/criteria`, {
        criteria: rows.map((r) => ({
          code: r.code,
          title: r.title.trim(),
          descriptor: r.descriptor,
          max_score: Number(r.max),
          weight: r.weight === "" ? null : Number(r.weight) / 100,
          levels: r.levels,
        })),
      }),
    onSuccess: (v) => {
      toast.success("Criteria saved.");
      onDirty(false);
      onSaved(v);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  function submit() {
    const e: Record<string, string> = {};
    for (const r of rows) {
      if (!r.title.trim()) e[r.id] = "Give this criterion a title.";
      else if (!(Number(r.max) > 0)) e[r.id] = "Maximum marks must be more than 0.";
      else if (r.weight !== "" && !(Number(r.weight) >= 0 && Number(r.weight) <= 100)) e[r.id] = "Weight must be from 0 to 100.";
    }
    setErrors(e);
    if (Object.keys(e).length === 0) save.mutate();
  }

  return (
    <div>
      <TableWrap className="rounded-[var(--r)] border border-line">
        <Table>
          <thead>
            <tr>
              <Th className="w-14">Code</Th>
              <Th>Criterion</Th>
              <Th numeric className="w-24">Max marks</Th>
              <Th numeric className="w-28">Weight</Th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const expanded = open === r.id || !!errors[r.id];
              return (
                <Tr key={r.id} className="align-top">
                  <Td className="align-top font-mono text-[12.5px] text-fg-muted">{r.code}</Td>
                  <Td className="align-top">
                    {editable ? (
                      <div className="space-y-2">
                        <Input aria-label={`Title of ${r.code}`} value={r.title} onChange={(e) => update(r.id, { title: e.target.value })} invalid={!!errors[r.id]} />
                        {expanded ? (
                          <Textarea aria-label={`Descriptor of ${r.code}`} rows={5} value={r.descriptor} onChange={(e) => update(r.id, { descriptor: e.target.value })} />
                        ) : (
                          <p className="line-clamp-2 text-[12.5px] text-fg-muted">{r.descriptor || "No descriptor."}</p>
                        )}
                      </div>
                    ) : (
                      <div>
                        <div className="font-medium">{r.title}</div>
                        <p className={cn("mt-1 whitespace-pre-line text-[12.5px] text-fg-muted", !expanded && "line-clamp-2")}>{r.descriptor || "No descriptor."}</p>
                      </div>
                    )}
                    {r.levels.length > 0 ? (
                      <div className="mt-2 flex flex-wrap gap-1" aria-label={`Level bands of ${r.code}`}>
                        {r.levels.map((l) => (
                          <Badge key={l.label} tone="outline" title={l.text}>
                            {l.label}
                            {l.min !== null && l.min !== undefined && l.max !== null && l.max !== undefined ? ` ${l.min}-${l.max}` : ""}
                          </Badge>
                        ))}
                      </div>
                    ) : (
                      <p className="mt-2 text-[12px] text-warning">No level bands found.</p>
                    )}
                    <button type="button" className="mt-2 text-[12.5px] font-medium text-link hover:underline" onClick={() => setOpen(expanded && !errors[r.id] ? null : r.id)} aria-expanded={expanded}>
                      {expanded ? "Show less" : editable ? "Edit descriptor" : "Show full descriptor"}
                    </button>
                    {errors[r.id] && <p className="mt-1.5 text-[12.5px] font-medium text-danger" role="alert">{errors[r.id]}</p>}
                  </Td>
                  <Td numeric className="align-top">
                    {editable ? <Input aria-label={`Maximum marks for ${r.code}`} inputMode="decimal" value={r.max} onChange={(e) => update(r.id, { max: e.target.value.replace(/[^\d.]/g, "") })} className="num text-right" /> : r.max}
                  </Td>
                  <Td numeric className="align-top">
                    {editable ? (
                      <Input aria-label={`Weight of ${r.code} in percent`} inputMode="decimal" value={r.weight} onChange={(e) => update(r.id, { weight: e.target.value.replace(/[^\d.]/g, "") })} className="num text-right" trailing={<span className="pr-2 text-fg-subtle">%</span>} />
                    ) : (
                      `${r.weight}%`
                    )}
                  </Td>
                </Tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan={3} className="px-4 py-2.5 text-right text-[12.5px] text-fg-muted sm:px-5">
                Weights add up to
              </td>
              <td className={cn("num px-4 py-2.5 text-right text-[13.5px] font-semibold sm:px-5", totalOk ? "text-success" : "text-warning")}>{Math.round(total * 100) / 100}%</td>
            </tr>
          </tfoot>
        </Table>
      </TableWrap>
      {!totalOk && <p className="mt-2 text-[12.5px] text-warning">The weights should add up to 100%.</p>}
      {editable && (
        <div className="mt-3 flex items-center gap-2">
          <Button size="sm" onClick={submit} loading={save.isPending} disabled={!dirty}>
            Save criteria
          </Button>
          {dirty && (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setRows(initial);
                setErrors({});
                onDirty(false);
              }}
            >
              Discard changes
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

/* ----------------------------------------------------------------------------- brief */

function BriefCard({ campaignId }: { campaignId: string }) {
  const q = useBrief(campaignId);
  const qc = useQueryClient();
  const refresh = useRefreshCampaign(campaignId);
  const confirm = useConfirm();
  const [openSection, setOpenSection] = useState<number | null>(null);

  const upload = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api.upload<BriefView>(`/campaigns/${campaignId}/brief`, form);
    },
    onSuccess: (v) => {
      qc.setQueryData(campaignKeys.brief(campaignId), v);
      void refresh();
      setOpenSection(null);
      toast.success("Assignment brief uploaded.");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (q.isPending) return <PanelSkeleton rows={2} />;
  if (q.isError) return <QueryError error={q.error} onRetry={() => q.refetch()} />;
  const { brief, can_edit } = q.data;

  async function pick(file: File) {
    if (brief) {
      const { confirmed } = await confirm({ title: "Replace the assignment brief?", message: "The Pitch Coach will use the new brief from now on. Earlier versions are kept.", confirmLabel: "Replace brief" });
      if (!confirmed) return;
    }
    upload.mutate(file);
  }

  return (
    <Card>
      <CardHeader
        title="Assignment brief"
        description="The Pitch Coach explains this document to students. It never writes their pitch for them."
        icon={<IconTile><FileText /></IconTile>}
        actions={can_edit ? <FilePicker label={brief ? "Replace brief" : "Upload brief"} onPick={pick} loading={upload.isPending} variant={brief ? "secondary" : "primary"} /> : undefined}
      />
      {!brief ? (
        <EmptyState compact icon={BookOpenCheck} title="No brief yet">
          Upload the assignment brief so the Pitch Coach can answer questions about it.
        </EmptyState>
      ) : (
        <CardBody className="space-y-4">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-fg-muted">
            <span>Version {brief.version_no}</span>
            <span aria-hidden>·</span>
            <span>{brief.source_filename ?? "Typed in"}</span>
            <span aria-hidden>·</span>
            <span>Uploaded {date(brief.uploaded_at)}</span>
            {brief.status !== "ready" && <Badge tone="warning">{brief.status}</Badge>}
            {brief.download_url && (
              <a href={brief.download_url} download className="inline-flex items-center gap-1 font-medium text-link hover:underline">
                <Download className="size-3.5" aria-hidden /> Download original
              </a>
            )}
          </div>
          <div>
            <div className="mb-2 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Sections the Coach can read</div>
            {brief.sections.length === 0 ? (
              <p className="text-[13px] text-fg-muted">No headings were found, so the Coach reads the brief as one piece.</p>
            ) : (
              <ul className="divide-y divide-line rounded-[var(--r)] border border-line">
                {brief.sections.map((s, i) => {
                  const text = brief.text.slice(s.char_start, s.char_end).trim();
                  const isOpen = openSection === i;
                  return (
                    <li key={`${s.char_start}-${i}`}>
                      <button type="button" onClick={() => setOpenSection(isOpen ? null : i)} aria-expanded={isOpen} className="flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-[13.5px] hover:bg-surface-2">
                        <span className="min-w-0 truncate font-medium">{s.heading ?? "Introduction"}</span>
                        <span className="num shrink-0 text-[12px] text-fg-subtle">{num(text.split(/\s+/).filter(Boolean).length)} words</span>
                      </button>
                      {isOpen && (
                        <div className="px-3 pb-3">
                          <QuoteBlock tone="brief" source={`Brief, ${s.heading ?? "introduction"}`}>
                            <span className="whitespace-pre-line">{text.length > 1600 ? `${text.slice(0, 1600)}...` : text}</span>
                          </QuoteBlock>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </CardBody>
      )}
    </Card>
  );
}
