import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { QueryClient, injectMutation } from '@tanstack/angular-query';
import {
  LucideDownload,
  LucideFileText,
  LucideLink2,
  LucidePresentation,
  LucideRefreshCw,
  LucideTrash2,
  LucideUpload,
  LucideVideo,
} from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../../core/api';
import { dateTime, num, relative } from '../../../core/format';
import { injectSubmission, type SubmissionVersion } from '../../../core/queries/participant';
import { ToastService } from '../../../core/toast';
import { FileUploads } from '../../../core/uploads';
import { checkUpload } from '../../../core/utils';
import { Badge } from '../../../ui/badge';
import { Button, IconButton } from '../../../ui/button';
import { Card, CardBody, CardHeader, IconTile } from '../../../ui/card';
import { Meter } from '../../../ui/data';
import { ConfirmService } from '../../../ui/dialog';
import { Notice, Skeleton, Spinner } from '../../../ui/feedback';
import { Field, Input } from '../../../ui/field';

type Slot = 'proposal' | 'slides' | 'video';
type UploadVars = { slot: 'proposal' | 'slides'; file: File };

function size(bytes?: number | null): string {
  if (!bytes) return '';
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/** One row of the submission card: an icon and title on the left, content and actions on the right. */
@Component({
  selector: 'pf-slot-row',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'grid gap-3 py-4 first:pt-0 last:pb-0 sm:grid-cols-[180px_1fr] sm:gap-5' },
  template: `
    <div class="flex gap-2.5">
      <span class="mt-0.5 text-fg-muted [&_svg]:size-4"><ng-content select="[icon]" /></span>
      <div>
        <h3 class="text-[13.5px] font-semibold">{{ title() }}</h3>
        <p class="text-[12.5px] text-fg-muted">{{ hint() }}</p>
      </div>
    </div>
    <div class="min-w-0 space-y-2">
      <div><ng-content /></div>
      <div class="flex flex-wrap gap-2 empty:hidden"><ng-content select="[actions]" /></div>
    </div>
  `,
})
export class SlotRow {
  readonly title = input.required<string>();
  readonly hint = input.required<string>();
}

const VIDEO_PROVIDERS: Record<string, string> = {
  youtube: 'YouTube',
  vimeo: 'Vimeo',
  drive: 'Google Drive',
  onedrive: 'OneDrive',
};

@Component({
  selector: 'pf-submission-card',
  imports: [
    Badge,
    Button,
    IconButton,
    Card,
    CardBody,
    CardHeader,
    IconTile,
    Meter,
    Notice,
    Skeleton,
    Spinner,
    Field,
    Input,
    SlotRow,
    LucideDownload,
    LucideFileText,
    LucideLink2,
    LucidePresentation,
    LucideRefreshCw,
    LucideTrash2,
    LucideUpload,
    LucideVideo,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (query.isLoading()) {
      <pf-card>
        <pf-card-header title="Your submission" />
        <pf-card-body class="space-y-4">
          <pf-skeleton class="h-14" />
          <pf-skeleton class="h-14" />
          <pf-skeleton class="h-14" />
        </pf-card-body>
      </pf-card>
    } @else if (query.data(); as data) {
      @let proposal = data.current?.proposal ?? null;
      @let slides = data.current?.slides ?? null;
      @let video = data.current?.video ?? null;
      @let san = data.current?.sanitisation;
      <pf-card>
        <pf-card-header
          title="Your submission"
          [description]="open() ? 'Replace any file as often as you like before the campaign locks.' : 'The files your lecturer and the AI Judge read.'"
        >
          <pf-icon-tile icon tone="primary"><svg lucideFileText></svg></pf-icon-tile>
          <pf-badge actions [tone]="done() === 3 ? 'success' : 'neutral'">{{ done() }} of 3 added</pf-badge>
        </pf-card-header>
        <pf-card-body>
          @if (!open()) {
            <pf-notice tone="neutral" class="mb-4" title="Uploads are closed">You can upload while the campaign is open or in funding.</pf-notice>
          }

          <div class="divide-y divide-line">
            <pf-slot-row title="Proposal" [hint]="data.limits.proposal_types.join(', ') + ', up to ' + data.limits.proposal_mb + ' MB'">
              <svg icon lucideFileText></svg>
              @if (!proposal) {
                <p class="text-[13.5px] text-fg-muted">Nothing uploaded yet. The Pitch Coach and the AI Judge read this file.</p>
              } @else if (proposal.status === 'processing') {
                <p class="flex items-center gap-2 text-[13.5px]" aria-live="polite">
                  <pf-spinner [size]="14" /> Checking <span class="font-medium">{{ proposal.filename }}</span>. This takes a moment.
                </p>
              } @else if (proposal.status === 'failed') {
                <pf-notice tone="danger" [title]="'We could not read ' + proposal.filename">{{ proposal.error ?? 'Try a different file, or export it as a PDF again.' }}</pf-notice>
              } @else {
                <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13.5px]">
                  <span class="font-medium">{{ proposal.filename }}</span>
                  <pf-badge tone="success">Ready</pf-badge>
                  <span class="text-fg-muted">{{ proposal.word_count ? num(proposal.word_count) + ' words' : '' }} {{ size(proposal.size) ? '· ' + size(proposal.size) : '' }}</span>
                  <a [href]="proposal.download_url" class="inline-flex items-center gap-1 text-link hover:underline" download>
                    <svg lucideDownload class="size-3.5" aria-hidden="true"></svg> Download
                  </a>
                </div>
              }
              @if (fileError(); as fe) {
                @if (fe.slot === 'proposal') {
                  <p class="mt-2 text-[12.5px] font-medium text-danger" role="alert">{{ fe.message }}</p>
                }
              }
              @if (busy() === 'proposal' && progress() !== null) {
                <div class="mt-2 max-w-sm space-y-1">
                  <pf-meter [value]="percent()" [max]="100" size="sm" label="Proposal upload progress" />
                  <p class="num text-[12.5px] text-fg-muted" aria-live="polite">{{ percent() < 100 ? 'Uploading ' + percent() + '%' : 'Checking the file...' }}</p>
                </div>
              }
              @if (open()) {
                <ng-container actions>
                  <button pfButton size="sm" [variant]="proposal ? 'secondary' : 'primary'" [loading]="busy() === 'proposal' && upload.isPending()" [disabled]="!!busy()" (click)="proposalFile.click()">
                    @if (proposal) {
                      <svg lucideRefreshCw></svg>
                    } @else {
                      <svg lucideUpload></svg>
                    }
                    {{ proposal ? 'Replace' : 'Upload proposal' }}
                  </button>
                  @if (proposal) {
                    <button pfButton size="sm" variant="ghost" [disabled]="!!busy()" (click)="remove('proposal', 'proposal')"><svg lucideTrash2></svg>Remove</button>
                  }
                </ng-container>
              }
            </pf-slot-row>

            <pf-slot-row title="Pitch slides" [hint]="data.limits.slides_types.join(', ') + ', up to ' + data.limits.slides_mb + ' MB'">
              <svg icon lucidePresentation></svg>
              @if (slides) {
                <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13.5px]">
                  <span class="font-medium">{{ slides.filename }}</span>
                  <span class="text-fg-muted">{{ size(slides.size) }}</span>
                  <a [href]="slides.download_url" class="inline-flex items-center gap-1 text-link hover:underline" download>
                    <svg lucideDownload class="size-3.5" aria-hidden="true"></svg> Download
                  </a>
                </div>
              } @else {
                <p class="text-[13.5px] text-fg-muted">Optional. Investors can open the slides from your pitch page.</p>
              }
              @if (fileError(); as fe) {
                @if (fe.slot === 'slides') {
                  <p class="mt-2 text-[12.5px] font-medium text-danger" role="alert">{{ fe.message }}</p>
                }
              }
              @if (busy() === 'slides' && progress() !== null) {
                <div class="mt-2 max-w-sm space-y-1">
                  <pf-meter [value]="percent()" [max]="100" size="sm" label="Slides upload progress" />
                  <p class="num text-[12.5px] text-fg-muted" aria-live="polite">{{ percent() < 100 ? 'Uploading ' + percent() + '%' : 'Checking the file...' }}</p>
                </div>
              }
              @if (open()) {
                <ng-container actions>
                  <button pfButton size="sm" [variant]="slides ? 'secondary' : 'primary'" [loading]="busy() === 'slides' && upload.isPending()" [disabled]="!!busy()" (click)="slidesFile.click()">
                    @if (slides) {
                      <svg lucideRefreshCw></svg>
                    } @else {
                      <svg lucideUpload></svg>
                    }
                    {{ slides ? 'Replace' : 'Upload slides' }}
                  </button>
                  @if (slides) {
                    <button pfButton size="sm" variant="ghost" [disabled]="!!busy()" (click)="remove('slides', 'slides')"><svg lucideTrash2></svg>Remove</button>
                  }
                </ng-container>
              }
            </pf-slot-row>

            <pf-slot-row title="Pitch video" hint="A link to YouTube, Vimeo or a shared drive">
              <svg icon lucideVideo></svg>
              @if (video) {
                <div class="mb-2 flex flex-wrap items-center gap-2 text-[13.5px]">
                  <svg lucideLink2 class="size-4 text-fg-muted" aria-hidden="true"></svg>
                  <a [href]="video.url" target="_blank" rel="noopener noreferrer" class="max-w-full truncate text-link hover:underline">{{ video.url }}</a>
                  <pf-badge>{{ providerLabel(video.provider) }}</pf-badge>
                  @if (open()) {
                    <button pfIconButton label="Remove video link" size="sm" [disabled]="!!busy()" (click)="remove('video', 'video link')"><svg lucideTrash2></svg></button>
                  }
                </div>
              }
              @if (open()) {
                <form (submit)="$event.preventDefault(); submitVideo()" class="flex flex-col gap-2 sm:flex-row sm:items-start">
                  <pf-field htmlFor="video-url" [error]="videoError()" class="flex-1">
                    <input
                      pfInput
                      id="video-url"
                      type="url"
                      inputmode="url"
                      placeholder="https://www.youtube.com/watch?v=..."
                      aria-label="Video link"
                      [value]="videoUrl()"
                      [invalid]="!!videoError()"
                      (input)="videoUrl.set($any($event.target).value); videoError.set(null)"
                    />
                  </pf-field>
                  <button pfButton type="submit" variant="secondary" [loading]="saveVideo.isPending()" [disabled]="!!busy() && busy() !== 'video'">
                    {{ video ? 'Replace link' : 'Save link' }}
                  </button>
                </form>
              } @else if (!video) {
                <p class="text-[13.5px] text-fg-muted">No video link.</p>
              }
            </pf-slot-row>
          </div>

          <input #proposalFile type="file" class="sr-only" tabindex="-1" aria-label="Choose proposal file" [accept]="data.limits.proposal_types.join(',')" (change)="pick('proposal', $event)" />
          <input #slidesFile type="file" class="sr-only" tabindex="-1" aria-label="Choose slides file" [accept]="data.limits.slides_types.join(',')" (change)="pick('slides', $event)" />

          @if ((san?.hidden_text_removed ?? 0) + (san?.instruction_like_removed ?? 0) > 0) {
            <pf-notice tone="warning" class="mt-4" title="We cleaned your proposal before anyone read it">
              {{ san?.hidden_text_removed ? num(san!.hidden_text_removed) + ' hidden characters were removed. ' : '' }}{{
                san?.instruction_like_removed ? num(san!.instruction_like_removed) + ' passages that read like instructions to an AI were replaced. ' : ''
              }}Your lecturer can see this.
            </pf-notice>
          }

          @if (data.history.length > 0) {
            <details class="group mt-5 rounded-[var(--r)] border border-line">
              <summary class="flex cursor-pointer list-none items-center justify-between px-3.5 py-2.5 text-[13px] font-medium [&::-webkit-details-marker]:hidden">
                <span>Version history</span>
                <span class="num text-fg-muted">{{ data.history.length }}</span>
              </summary>
              <ul class="divide-y divide-line border-t border-line">
                @for (v of data.history; track v.id) {
                  <li class="flex flex-wrap items-center gap-x-3 gap-y-0.5 px-3.5 py-2.5 text-[13px]">
                    <span class="num font-medium">v{{ v.version_no }}</span>
                    @if (v.is_current) {
                      <pf-badge tone="primary">Current</pf-badge>
                    }
                    <span class="min-w-0 flex-1 text-fg-muted">{{ v.change_summary }}</span>
                    <span class="text-fg-subtle" [title]="dateTime(v.submitted_at)">{{ v.submitted_by_name ? v.submitted_by_name + ', ' : '' }}{{ relative(v.submitted_at) }}</span>
                  </li>
                }
              </ul>
            </details>
          }
        </pf-card-body>
      </pf-card>
    } @else {
      <pf-card>
        <pf-card-header title="Your submission" />
        <pf-card-body>
          <pf-notice tone="danger" title="We could not load your submission">
            {{ errorMessage(query.error()) }}
            <button action pfButton size="sm" variant="secondary" (click)="query.refetch()">Try again</button>
          </pf-notice>
        </pf-card-body>
      </pf-card>
    }
  `,
})
export class SubmissionCard {
  protected providerLabel(provider: string | null | undefined): string {
    if (!provider) return 'Link';
    return VIDEO_PROVIDERS[provider] ?? provider.charAt(0).toUpperCase() + provider.slice(1);
  }
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  readonly tid = input.required<string>();
  readonly canUpload = input(false);
  protected readonly num = num;
  protected readonly size = size;
  protected readonly dateTime = dateTime;
  protected readonly relative = relative;
  protected readonly errorMessage = errorMessage;
  protected readonly query = injectSubmission(this.tid);
  protected readonly videoUrl = signal('');
  protected readonly videoError = signal<string | null>(null);
  protected readonly busy = signal<Slot | null>(null);
  /** Share of the file sent so far (0-1) during a direct upload; null when unknown. */
  protected readonly progress = signal<number | null>(null);
  protected readonly percent = computed(() => Math.round((this.progress() ?? 0) * 100));
  private readonly uploads = inject(FileUploads);
  /** Why the last chosen file was not sent, shown under the slot it was meant for. */
  protected readonly fileError = signal<{ slot: 'proposal' | 'slides'; message: string } | null>(null);
  protected readonly open = computed(() => this.canUpload() && !!this.query.data()?.can_upload);
  protected readonly done = computed(() => {
    const c = this.query.data()?.current;
    return [c?.proposal, c?.slides, c?.video].filter(Boolean).length;
  });

  private refresh(): void {
    for (const queryKey of [['submission', this.tid()], ['room', this.tid()], ['coach-limits', this.tid()]]) {
      void this.qc.invalidateQueries({ queryKey });
    }
  }

  protected readonly upload = injectMutation(() => ({
    // Straight to S3 with progress on AWS; the usual multipart upload on a laptop (core/uploads.ts).
    mutationFn: ({ slot, file }: UploadVars) =>
      this.uploads.send<SubmissionVersion>(`/teams/${this.tid()}/submission/${slot}`, file, (f) => this.progress.set(f)),
    onMutate: ({ slot }: UploadVars) => {
      this.busy.set(slot);
      this.progress.set(null);
    },
    onSuccess: (_d: SubmissionVersion, { slot }: UploadVars) => {
      this.toast.success(slot === 'proposal' ? 'Proposal uploaded. We are checking it now.' : 'Slides uploaded.');
      this.refresh();
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
    onSettled: () => {
      this.busy.set(null);
      this.progress.set(null);
    },
  }));

  protected readonly saveVideo = injectMutation(() => ({
    mutationFn: (url: string) => this.api.put<SubmissionVersion>(`/teams/${this.tid()}/submission/video`, { url }),
    onMutate: () => this.busy.set('video'),
    onSuccess: () => {
      this.toast.success('Video link saved.');
      this.videoUrl.set('');
      this.videoError.set(null);
      this.refresh();
    },
    onError: (e: Error) => {
      if (e instanceof ApiError && (e.field === 'url' || e.field === null)) this.videoError.set(e.message);
      else this.toast.error(errorMessage(e));
    },
    onSettled: () => this.busy.set(null),
  }));

  protected readonly clear = injectMutation(() => ({
    mutationFn: (slot: Slot) => this.api.delete<SubmissionVersion>(`/teams/${this.tid()}/submission/${slot}`),
    onMutate: (slot: Slot) => this.busy.set(slot),
    onSuccess: () => {
      this.toast.success('Removed.');
      this.refresh();
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
    onSettled: () => this.busy.set(null),
  }));

  protected async remove(slot: Slot, label: string): Promise<void> {
    const { confirmed } = await this.confirm.ask({
      title: `Remove your ${label}?`,
      message: 'This creates a new version without it. Earlier versions stay in the history.',
      confirmLabel: 'Remove',
      tone: 'danger',
    });
    if (confirmed) this.clear.mutate(slot);
  }

  protected pick(slot: 'proposal' | 'slides', e: Event): void {
    const el = e.target as HTMLInputElement;
    const file = el.files?.[0];
    el.value = '';
    this.fileError.set(null);
    if (!file) return;
    // Same limits the server enforces (they come with the submission data), checked first so a
    // too-large or wrong-type file is refused here with a clear message, not after a slow upload.
    const limits = this.query.data()?.limits;
    if (limits) {
      const problem =
        slot === 'proposal'
          ? checkUpload(file, { extensions: limits.proposal_types, maxMb: limits.proposal_mb, what: 'proposal' })
          : checkUpload(file, { extensions: limits.slides_types, maxMb: limits.slides_mb, what: 'slides' });
      if (problem) {
        this.fileError.set({ slot, message: problem });
        return;
      }
    }
    this.upload.mutate({ slot, file });
  }

  protected submitVideo(): void {
    if (!this.videoUrl().trim()) {
      this.videoError.set('Paste a link that starts with https://');
      return;
    }
    this.saveVideo.mutate(this.videoUrl().trim());
  }
}
