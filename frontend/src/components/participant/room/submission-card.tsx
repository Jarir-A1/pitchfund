"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Download, FileText, Link2, Presentation, RefreshCw, Trash2, Upload, Video } from "lucide-react";
import { useRef, useState, type ChangeEvent, type ReactNode } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button, IconButton } from "@/components/ui/button";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { useConfirm } from "@/components/ui/dialog";
import { Notice, Skeleton, Spinner } from "@/components/ui/feedback";
import { Field, Input } from "@/components/ui/field";
import { api, ApiError, errorMessage } from "@/lib/api";
import { dateTime, num, relative } from "@/lib/format";
import { useSubmission, type SubmissionVersion } from "@/lib/queries/participant";

type Slot = "proposal" | "slides" | "video";

function size(bytes?: number | null) {
  if (!bytes) return "";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function SlotRow({ icon, title, hint, children, actions }: { icon: ReactNode; title: string; hint: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <div className="grid gap-3 py-4 first:pt-0 last:pb-0 sm:grid-cols-[180px_1fr] sm:gap-5">
      <div className="flex gap-2.5">
        <span className="mt-0.5 text-fg-muted [&_svg]:size-4">{icon}</span>
        <div>
          <h3 className="text-[13.5px] font-semibold">{title}</h3>
          <p className="text-[12.5px] text-fg-muted">{hint}</p>
        </div>
      </div>
      <div className="min-w-0 space-y-2">
        <div>{children}</div>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
    </div>
  );
}

export function SubmissionCard({ tid, canUpload }: { tid: string; canUpload: boolean }) {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const query = useSubmission(tid);
  const proposalInput = useRef<HTMLInputElement>(null);
  const slidesInput = useRef<HTMLInputElement>(null);
  const [videoUrl, setVideoUrl] = useState("");
  const [videoError, setVideoError] = useState<string | null>(null);
  const [busy, setBusy] = useState<Slot | null>(null);

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["submission", tid] });
    qc.invalidateQueries({ queryKey: ["room", tid] });
    qc.invalidateQueries({ queryKey: ["coach-limits", tid] });
  };

  const upload = useMutation({
    mutationFn: ({ slot, file }: { slot: "proposal" | "slides"; file: File }) => {
      const form = new FormData();
      form.append("file", file);
      return api.upload<SubmissionVersion>(`/teams/${tid}/submission/${slot}`, form);
    },
    onMutate: ({ slot }) => setBusy(slot),
    onSuccess: (_d, { slot }) => {
      toast.success(slot === "proposal" ? "Proposal uploaded. We are checking it now." : "Slides uploaded.");
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
    onSettled: () => setBusy(null),
  });

  const saveVideo = useMutation({
    mutationFn: (url: string) => api.put<SubmissionVersion>(`/teams/${tid}/submission/video`, { url }),
    onMutate: () => setBusy("video"),
    onSuccess: () => {
      toast.success("Video link saved.");
      setVideoUrl("");
      setVideoError(null);
      refresh();
    },
    onError: (e) => {
      if (e instanceof ApiError && (e.field === "url" || e.field === null)) setVideoError(e.message);
      else toast.error(errorMessage(e));
    },
    onSettled: () => setBusy(null),
  });

  const clear = useMutation({
    mutationFn: (slot: Slot) => api.delete<SubmissionVersion>(`/teams/${tid}/submission/${slot}`),
    onMutate: (slot) => setBusy(slot),
    onSuccess: () => {
      toast.success("Removed.");
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
    onSettled: () => setBusy(null),
  });

  async function remove(slot: Slot, label: string) {
    const { confirmed } = await confirm({
      title: `Remove your ${label}?`,
      message: "This creates a new version without it. Earlier versions stay in the history.",
      confirmLabel: "Remove",
      tone: "danger",
    });
    if (confirmed) clear.mutate(slot);
  }

  function pick(slot: "proposal" | "slides") {
    return (e: ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      e.target.value = "";
      if (file) upload.mutate({ slot, file });
    };
  }

  if (query.isLoading) {
    return (
      <Card>
        <CardHeader title="Your submission" />
        <CardBody className="space-y-4">
          <Skeleton className="h-14" />
          <Skeleton className="h-14" />
          <Skeleton className="h-14" />
        </CardBody>
      </Card>
    );
  }
  if (query.isError || !query.data) {
    return (
      <Card>
        <CardHeader title="Your submission" />
        <CardBody>
          <Notice tone="danger" title="We could not load your submission" action={<Button size="sm" variant="secondary" onClick={() => query.refetch()}>Try again</Button>}>
            {errorMessage(query.error)}
          </Notice>
        </CardBody>
      </Card>
    );
  }

  const { current, history, limits } = query.data;
  const open = canUpload && query.data.can_upload;
  const proposal = current?.proposal ?? null;
  const slides = current?.slides ?? null;
  const video = current?.video ?? null;
  const done = [proposal, slides, video].filter(Boolean).length;
  const san = current?.sanitisation;
  const removed = (san?.hidden_text_removed ?? 0) + (san?.instruction_like_removed ?? 0);

  return (
    <Card>
      <CardHeader
        title="Your submission"
        description={
          open
            ? "Replace any file as often as you like before the campaign locks."
            : "The files your lecturer and the AI Judge read."
        }
        icon={<IconTile tone="primary"><FileText /></IconTile>}
        actions={<Badge tone={done === 3 ? "success" : "neutral"}>{done} of 3 added</Badge>}
      />
      <CardBody>
        {!open && (
          <Notice tone="neutral" className="mb-4" title="Uploads are closed">
            You can upload while the campaign is open or in funding.
          </Notice>
        )}

        <div className="divide-y divide-line">
          <SlotRow
            icon={<FileText />}
            title="Proposal"
            hint={`${limits.proposal_types.join(", ")}, up to ${limits.proposal_mb} MB`}
            actions={
              open && (
                <>
                  <Button size="sm" variant={proposal ? "secondary" : "primary"} icon={proposal ? <RefreshCw /> : <Upload />} loading={busy === "proposal" && upload.isPending} disabled={!!busy} onClick={() => proposalInput.current?.click()}>
                    {proposal ? "Replace" : "Upload proposal"}
                  </Button>
                  {proposal && (
                    <Button size="sm" variant="ghost" icon={<Trash2 />} disabled={!!busy} onClick={() => remove("proposal", "proposal")}>
                      Remove
                    </Button>
                  )}
                </>
              )
            }
          >
            {!proposal ? (
              <p className="text-[13.5px] text-fg-muted">Nothing uploaded yet. The Pitch Coach and the AI Judge read this file.</p>
            ) : proposal.status === "processing" ? (
              <p className="flex items-center gap-2 text-[13.5px]" aria-live="polite">
                <Spinner size={14} /> Checking <span className="font-medium">{proposal.filename}</span>. This takes a moment.
              </p>
            ) : proposal.status === "failed" ? (
              <Notice tone="danger" title={`We could not read ${proposal.filename}`}>
                {proposal.error ?? "Try a different file, or export it as a PDF again."}
              </Notice>
            ) : (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13.5px]">
                <span className="font-medium">{proposal.filename}</span>
                <Badge tone="success">Ready</Badge>
                <span className="text-fg-muted">
                  {proposal.word_count ? `${num(proposal.word_count)} words` : ""} {size(proposal.size) && `· ${size(proposal.size)}`}
                </span>
                <a href={proposal.download_url} className="inline-flex items-center gap-1 text-link hover:underline" download>
                  <Download className="size-3.5" aria-hidden /> Download
                </a>
              </div>
            )}
          </SlotRow>

          <SlotRow
            icon={<Presentation />}
            title="Pitch slides"
            hint={`${limits.slides_types.join(", ")}, up to ${limits.slides_mb} MB`}
            actions={
              open && (
                <>
                  <Button size="sm" variant={slides ? "secondary" : "primary"} icon={slides ? <RefreshCw /> : <Upload />} loading={busy === "slides" && upload.isPending} disabled={!!busy} onClick={() => slidesInput.current?.click()}>
                    {slides ? "Replace" : "Upload slides"}
                  </Button>
                  {slides && (
                    <Button size="sm" variant="ghost" icon={<Trash2 />} disabled={!!busy} onClick={() => remove("slides", "slides")}>
                      Remove
                    </Button>
                  )}
                </>
              )
            }
          >
            {slides ? (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13.5px]">
                <span className="font-medium">{slides.filename}</span>
                <span className="text-fg-muted">{size(slides.size)}</span>
                <a href={slides.download_url} className="inline-flex items-center gap-1 text-link hover:underline" download>
                  <Download className="size-3.5" aria-hidden /> Download
                </a>
              </div>
            ) : (
              <p className="text-[13.5px] text-fg-muted">Optional. Investors can open the slides from your pitch page.</p>
            )}
          </SlotRow>

          <SlotRow icon={<Video />} title="Pitch video" hint="A link to YouTube, Vimeo or a shared drive">
            {video && (
              <div className="mb-2 flex flex-wrap items-center gap-2 text-[13.5px]">
                <Link2 className="size-4 text-fg-muted" aria-hidden />
                <a href={video.url} target="_blank" rel="noopener noreferrer" className="max-w-full truncate text-link hover:underline">
                  {video.url}
                </a>
                <Badge>{video.provider}</Badge>
                {open && (
                  <IconButton label="Remove video link" size="sm" disabled={!!busy} onClick={() => remove("video", "video link")}>
                    <Trash2 />
                  </IconButton>
                )}
              </div>
            )}
            {open ? (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!videoUrl.trim()) {
                    setVideoError("Paste a link that starts with https://");
                    return;
                  }
                  saveVideo.mutate(videoUrl.trim());
                }}
                className="flex flex-col gap-2 sm:flex-row sm:items-start"
              >
                <Field htmlFor="video-url" error={videoError} className="flex-1">
                  <Input
                    id="video-url"
                    type="url"
                    inputMode="url"
                    placeholder="https://www.youtube.com/watch?v=..."
                    aria-label="Video link"
                    value={videoUrl}
                    invalid={!!videoError}
                    onChange={(e) => {
                      setVideoUrl(e.target.value);
                      setVideoError(null);
                    }}
                  />
                </Field>
                <Button type="submit" variant="secondary" loading={saveVideo.isPending} disabled={!!busy && busy !== "video"}>
                  {video ? "Replace link" : "Save link"}
                </Button>
              </form>
            ) : (
              !video && <p className="text-[13.5px] text-fg-muted">No video link.</p>
            )}
          </SlotRow>
        </div>

        <input ref={proposalInput} type="file" className="sr-only" tabIndex={-1} aria-label="Choose proposal file" accept={limits.proposal_types.join(",")} onChange={pick("proposal")} />
        <input ref={slidesInput} type="file" className="sr-only" tabIndex={-1} aria-label="Choose slides file" accept={limits.slides_types.join(",")} onChange={pick("slides")} />

        {removed > 0 && (
          <Notice tone="warning" className="mt-4" title="We cleaned your proposal before anyone read it">
            {san?.hidden_text_removed ? `${num(san.hidden_text_removed)} hidden characters were removed. ` : ""}
            {san?.instruction_like_removed ? `${num(san.instruction_like_removed)} passages that read like instructions to an AI were replaced. ` : ""}
            Your lecturer can see this.
          </Notice>
        )}

        {history.length > 0 && (
          <details className="group mt-5 rounded-[var(--r)] border border-line">
            <summary className="flex cursor-pointer list-none items-center justify-between px-3.5 py-2.5 text-[13px] font-medium [&::-webkit-details-marker]:hidden">
              <span>Version history</span>
              <span className="num text-fg-muted">{history.length}</span>
            </summary>
            <ul className="divide-y divide-line border-t border-line">
              {history.map((v) => (
                <li key={v.id} className="flex flex-wrap items-center gap-x-3 gap-y-0.5 px-3.5 py-2.5 text-[13px]">
                  <span className="num font-medium">v{v.version_no}</span>
                  {v.is_current && <Badge tone="primary">Current</Badge>}
                  <span className="min-w-0 flex-1 text-fg-muted">{v.change_summary}</span>
                  <span className="text-fg-subtle" title={dateTime(v.submitted_at)}>
                    {v.submitted_by_name ? `${v.submitted_by_name}, ` : ""}
                    {relative(v.submitted_at)}
                  </span>
                </li>
              ))}
            </ul>
          </details>
        )}
      </CardBody>
    </Card>
  );
}
