import { ChangeDetectionStrategy, Component, booleanAttribute, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { QueryClient, injectMutation } from '@tanstack/angular-query';
import {
  LucideBookOpenCheck,
  LucideDownload,
  LucideFileText,
  LucideRefreshCw,
  LucideScrollText,
  LucideShieldCheck,
  LucideUpload,
} from '@lucide/angular';
import { Api, errorMessage } from '../../core/api';
import { date, num } from '../../core/format';
import {
  campaignKeys,
  injectBrief,
  injectRefreshCampaign,
  injectRubric,
  type BriefView,
  type CampaignDetail,
  type CriterionOut,
  type LevelBand,
  type RubricView,
} from '../../core/queries/campaign';
import { ToastService } from '../../core/toast';
import { checkUpload } from '../../core/utils';
import { Badge } from '../../ui/badge';
import { Button, type ButtonVariant } from '../../ui/button';
import { Card, CardBody, CardFooter, CardHeader, IconTile } from '../../ui/card';
import { TABLE } from '../../ui/data';
import { ConfirmService } from '../../ui/dialog';
import { EmptyState, Notice } from '../../ui/feedback';
import { Input, InputGroup } from '../../ui/field';
import { QuoteBlock } from '../../ui/quote';
import { PanelSkeleton, QueryError } from './common';

const ACCEPT = '.pdf,.docx,.txt,.md';

/**
 * The server's rules for the rubric and the brief (DOCUMENT_EXTS and max_upload_mb_document in the
 * backend). The API does not send them for these two uploads, unlike the team submission, so they
 * are repeated here; the server still has the last word.
 */
const DOCUMENT_UPLOAD = { extensions: ACCEPT.split(','), maxMb: 10 };

type Issue = { code: string | null; kind: string; message: string };
type Report = { issues?: Issue[]; parse_warnings?: string[]; extract_warnings?: string[]; hidden_text_removed?: number; parse_quality?: string | null };

/** A button that opens the file chooser. */
@Component({
  selector: 'pf-file-picker',
  imports: [Button, LucideUpload],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    <input #file type="file" [accept]="accept()" class="sr-only" tabindex="-1" [attr.aria-label]="label()" (change)="onChange($event)" />
    <button pfButton size="sm" [variant]="variant()" [loading]="loading()" [disabled]="disabled()" (click)="file.click()">
      <svg lucideUpload></svg>{{ label() }}
    </button>
  `,
})
export class FilePicker {
  readonly label = input.required<string>();
  readonly accept = input(ACCEPT);
  readonly loading = input(false, { transform: booleanAttribute });
  readonly disabled = input(false, { transform: booleanAttribute });
  readonly variant = input<ButtonVariant>('secondary');
  readonly picked = output<File>();

  protected onChange(e: Event): void {
    const el = e.target as HTMLInputElement;
    const file = el.files?.[0];
    el.value = '';
    if (file) this.picked.emit(file);
  }
}

type Draft = { id: string; code: string; title: string; descriptor: string; max: string; weight: string; levels: LevelBand[] };

const toPercent = (w: number) => String(Math.round(w * 10000) / 100);

@Component({
  selector: 'pf-criteria-editor',
  imports: [Badge, Button, Input, InputGroup, ...TABLE],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <div pfTableWrap class="rounded-[var(--r)] border border-line">
      <table pfTable>
        <thead>
          <tr>
            <th pfTh class="w-14">Code</th>
            <th pfTh>Criterion</th>
            <th pfTh numeric class="w-24">Max marks</th>
            <th pfTh numeric class="w-28">Weight</th>
          </tr>
        </thead>
        <tbody>
          @for (r of rows(); track r.id) {
            @let expanded = open() === r.id || !!errors()[r.id];
            <tr pfTr class="align-top">
              <td pfTd class="align-top font-mono text-[12.5px] text-fg-muted">{{ r.code }}</td>
              <td pfTd class="align-top">
                @if (editable()) {
                  <div class="space-y-2">
                    <input pfInput [attr.aria-label]="'Title of ' + r.code" [value]="r.title" (input)="update(r.id, { title: $any($event.target).value })" [invalid]="!!errors()[r.id]" />
                    @if (expanded) {
                      <textarea pfInput [attr.aria-label]="'Descriptor of ' + r.code" rows="5" [value]="r.descriptor" (input)="update(r.id, { descriptor: $any($event.target).value })"></textarea>
                    } @else {
                      <p class="line-clamp-2 text-[12.5px] text-fg-muted">{{ r.descriptor || 'No descriptor.' }}</p>
                    }
                  </div>
                } @else {
                  <div>
                    <div class="font-medium">{{ r.title }}</div>
                    <p [class]="expanded ? 'mt-1 whitespace-pre-line text-[12.5px] text-fg-muted' : 'mt-1 line-clamp-2 whitespace-pre-line text-[12.5px] text-fg-muted'">
                      {{ r.descriptor || 'No descriptor.' }}
                    </p>
                  </div>
                }
                @if (r.levels.length > 0) {
                  <div class="mt-2 flex flex-wrap gap-1" [attr.aria-label]="'Level bands of ' + r.code">
                    @for (l of r.levels; track l.label) {
                      <pf-badge tone="outline" [attr.title]="l.text">{{ l.label }}{{ l.min !== null && l.min !== undefined && l.max !== null && l.max !== undefined ? ' ' + l.min + '-' + l.max : '' }}</pf-badge>
                    }
                  </div>
                } @else {
                  <p class="mt-2 text-[12px] text-warning">No level bands found.</p>
                }
                <button
                  type="button"
                  class="mt-2 text-[12.5px] font-medium text-link hover:underline"
                  (click)="open.set(expanded && !errors()[r.id] ? null : r.id)"
                  [attr.aria-expanded]="expanded"
                >
                  {{ expanded ? 'Show less' : editable() ? 'Edit descriptor' : 'Show full descriptor' }}
                </button>
                @if (errors()[r.id]) {
                  <p class="mt-1.5 text-[12.5px] font-medium text-danger" role="alert">{{ errors()[r.id] }}</p>
                }
              </td>
              <td pfTd numeric class="align-top">
                @if (editable()) {
                  <input pfInput class="num text-right" [attr.aria-label]="'Maximum marks for ' + r.code" inputmode="decimal" [value]="r.max" (input)="numberInput($event, r.id, 'max')" />
                } @else {
                  {{ r.max }}
                }
              </td>
              <td pfTd numeric class="align-top">
                @if (editable()) {
                  <pf-input-group [leading]="false" trailing>
                    <input pfInput class="num text-right" [attr.aria-label]="'Weight of ' + r.code + ' in percent'" inputmode="decimal" [value]="r.weight" (input)="numberInput($event, r.id, 'weight')" />
                    <span trailing class="pr-2 text-fg-subtle">%</span>
                  </pf-input-group>
                } @else {
                  {{ r.weight }}%
                }
              </td>
            </tr>
          }
        </tbody>
        <tfoot>
          <tr>
            <td colspan="3" class="px-4 py-2.5 text-right text-[12.5px] text-fg-muted sm:px-5">Weights add up to</td>
            <td [class]="totalOk() ? 'num px-4 py-2.5 text-right text-[13.5px] font-semibold text-success sm:px-5' : 'num px-4 py-2.5 text-right text-[13.5px] font-semibold text-warning sm:px-5'">
              {{ round2(total()) }}%
            </td>
          </tr>
        </tfoot>
      </table>
    </div>
    @if (!totalOk()) {
      <p class="mt-2 text-[12.5px] text-warning">The weights should add up to 100%.</p>
    }
    @if (editable()) {
      <div class="mt-3 flex items-center gap-2">
        <button pfButton size="sm" (click)="submit()" [loading]="save.isPending()" [disabled]="!dirty()">Save criteria</button>
        @if (dirty()) {
          <button pfButton size="sm" variant="ghost" (click)="discard()">Discard changes</button>
        }
      </div>
    }
  `,
})
export class CriteriaEditor {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  readonly campaignId = input.required<string>();
  readonly criteria = input.required<CriterionOut[]>();
  readonly editable = input(false, { transform: booleanAttribute });
  readonly dirtyChange = output<boolean>();
  readonly saved = output<RubricView>();

  private readonly initial = computed<Draft[]>(() =>
    this.criteria().map((c) => ({
      id: c.id,
      code: c.code,
      title: c.title,
      descriptor: c.descriptor,
      max: String(c.max_score),
      weight: toPercent(c.weight),
      levels: c.levels,
    })),
  );
  protected readonly rows = signal<Draft[]>([]);
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly open = signal<string | null>(null);
  protected readonly dirty = computed(() => JSON.stringify(this.rows()) !== JSON.stringify(this.initial()));
  protected readonly total = computed(() => this.rows().reduce((n, r) => n + (Number(r.weight) || 0), 0));
  protected readonly totalOk = computed(() => Math.abs(this.total() - 100) < 0.01);
  protected readonly round2 = (n: number) => Math.round(n * 100) / 100;

  constructor() {
    // New criteria from the server (upload, re-read, save, confirm): start again from them.
    effect(() => {
      const fresh = this.initial();
      untracked(() => {
        this.rows.set(fresh);
        this.errors.set({});
        this.dirtyChange.emit(false);
      });
    });
  }

  protected readonly save = injectMutation(() => ({
    mutationFn: () =>
      this.api.put<RubricView>(`/campaigns/${this.campaignId()}/rubric/criteria`, {
        criteria: this.rows().map((r) => ({
          code: r.code,
          title: r.title.trim(),
          descriptor: r.descriptor,
          max_score: Number(r.max),
          weight: r.weight === '' ? null : Number(r.weight) / 100,
          levels: r.levels,
        })),
      }),
    onSuccess: (v: RubricView) => {
      this.toast.success('Criteria saved.');
      this.dirtyChange.emit(false);
      this.saved.emit(v);
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected update(id: string, patch: Partial<Draft>): void {
    this.rows.update((prev) => prev.map((r) => (r.id === id ? { ...r, ...patch } : r)));
    this.errors.update((p) => ({ ...p, [id]: '' }));
    this.dirtyChange.emit(true);
  }

  protected numberInput(e: Event, id: string, key: 'max' | 'weight'): void {
    const el = e.target as HTMLInputElement;
    const cleaned = el.value.replace(/[^\d.]/g, '');
    if (cleaned !== el.value) el.value = cleaned;
    this.update(id, { [key]: cleaned });
  }

  protected discard(): void {
    this.rows.set(this.initial());
    this.errors.set({});
    this.dirtyChange.emit(false);
  }

  protected submit(): void {
    const e: Record<string, string> = {};
    for (const r of this.rows()) {
      if (!r.title.trim()) e[r.id] = 'Give this criterion a title.';
      else if (!(Number(r.max) > 0)) e[r.id] = 'Maximum marks must be more than 0.';
      else if (r.weight !== '' && !(Number(r.weight) >= 0 && Number(r.weight) <= 100)) e[r.id] = 'Weight must be from 0 to 100.';
    }
    this.errors.set(e);
    if (Object.keys(e).length === 0) this.save.mutate();
  }
}

/* ----------------------------------------------------------------------------- rubric */

@Component({
  selector: 'pf-rubric-card',
  imports: [
    Badge,
    Button,
    Card,
    CardBody,
    CardFooter,
    CardHeader,
    IconTile,
    EmptyState,
    Notice,
    PanelSkeleton,
    QueryError,
    FilePicker,
    CriteriaEditor,
    LucideDownload,
    LucideRefreshCw,
    LucideScrollText,
    LucideShieldCheck,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (q.isPending()) {
      <pf-panel-skeleton [rows]="4" />
    } @else if (q.isError()) {
      <pf-query-error [error]="q.error()" (retry)="q.refetch()" />
    } @else if (q.data(); as data) {
      @if (fileError(); as problem) {
        <pf-notice tone="danger" title="That file was not uploaded">{{ problem }}</pf-notice>
      }
      @if (!data.rubric) {
        <pf-card>
          <pf-card-header title="Marking rubric"><pf-icon-tile icon tone="primary"><svg lucideScrollText></svg></pf-icon-tile></pf-card-header>
          <pf-empty-state [icon]="scrollIcon" title="Upload your marking rubric">
            Use a PDF, Word, text or Markdown file. PitchFund reads the criteria and you check them before anything is used.
            {{ !data.can_edit ? ' The rubric can no longer be changed in this stage.' : '' }}
            @if (data.can_edit) {
              <pf-file-picker action label="Upload rubric" variant="primary" (picked)="pickRubric($event)" [loading]="upload.isPending()" />
            }
          </pf-empty-state>
        </pf-card>
      } @else {
        @let rubric = data.rubric;
        @let isConfirmed = rubric.status === 'confirmed';
        @let editable = data.can_edit && !isConfirmed;
        <pf-card>
          <pf-card-header title="Marking rubric">
            <pf-icon-tile icon tone="primary"><svg lucideScrollText></svg></pf-icon-tile>
            <span description class="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
              <span>Version {{ rubric.version_no }}</span>
              <span aria-hidden="true">·</span>
              <span>{{ rubric.source_filename ?? 'Typed in' }}</span>
              <span aria-hidden="true">·</span>
              <span>Uploaded {{ date(rubric.uploaded_at) }}</span>
            </span>
            <span actions class="flex flex-wrap items-center gap-2">
              @if (isConfirmed) {
                <pf-badge tone="success"><svg lucideShieldCheck></svg>Confirmed {{ date(rubric.confirmed_at) }}</pf-badge>
              } @else {
                <pf-badge tone="warning">Needs your check</pf-badge>
              }
              <pf-badge [tone]="rubric.parse_method === 'llm' ? 'ai' : 'neutral'" title="How the criteria were read from the file.">
                {{ rubric.parse_method === 'heuristic' ? 'Split into criteria automatically' : rubric.parse_method === 'manual' ? 'Edited by you' : 'Split into criteria with AI' }}
              </pf-badge>
            </span>
          </pf-card-header>
          <pf-card-body class="space-y-4">
            @if (!isConfirmed && !data.can_edit) {
              <pf-notice tone="warning" title="This version was never confirmed">
                {{
                  rubric.version_no > 1
                    ? 'The AI Judge and the Pitch Coach use the earlier confirmed version. This draft cannot be changed at this stage.'
                    : 'This draft cannot be changed at this stage.'
                }}
              </pf-notice>
            }
            @if (editable && rubric.version_no > 1 && data.campaign_status === 'open') {
              <pf-notice tone="info" title="This new version is not in force yet">
                Until you confirm it, the AI Judge and the Pitch Coach use the earlier confirmed version. Confirm it before you start the investment window.
              </pf-notice>
            }
            @if (report().hidden_text_removed) {
              <pf-notice tone="warning" title="Hidden text was removed">
                {{ num(report().hidden_text_removed) }} characters of hidden text were removed from this file before it was read.
              </pf-notice>
            }
            @if (report().parse_quality === 'low') {
              <pf-notice tone="warning" title="The file was hard to read">Check each criterion against your original document, or read the file again with AI.</pf-notice>
            }
            @for (i of issues(); track $index) {
              <pf-notice tone="warning" [title]="i.code ? 'Criterion ' + i.code : 'Check the rubric'">{{ i.message }}</pf-notice>
            }
            @for (w of warnings(); track w) {
              <pf-notice tone="info">{{ w }}</pf-notice>
            }
            @if (upload.isError()) {
              <pf-notice tone="danger" title="The upload failed">{{ errorMessage(upload.error()) }}</pf-notice>
            }
            @if (reparse.isError()) {
              <pf-notice tone="danger" title="We could not read the rubric again">{{ errorMessage(reparse.error()) }}</pf-notice>
            }
            @if (reparse.isPending()) {
              <p class="text-[13px] text-fg-muted" aria-live="polite">Reading the rubric. This can take up to a minute.</p>
            }
            <pf-criteria-editor [campaignId]="campaignId()" [criteria]="rubric.criteria" [editable]="editable" (dirtyChange)="dirty.set($event)" (saved)="put($event)" />
          </pf-card-body>
          <pf-card-footer class="justify-between">
            <div class="flex flex-wrap items-center gap-2">
              @if (rubric.download_url) {
                <a pfButton size="sm" variant="ghost" [href]="rubric.download_url" download><svg lucideDownload></svg>Download original</a>
              }
            </div>
            @if (data.can_edit) {
              <div class="flex flex-wrap items-center gap-2">
                <pf-file-picker label="Replace file" (picked)="pickRubric($event)" [loading]="upload.isPending()" [disabled]="busy()" />
                <button pfButton size="sm" variant="secondary" (click)="askReparse()" [loading]="reparse.isPending()" [disabled]="busy()"><svg lucideRefreshCw></svg>Read again with AI</button>
                @if (!isConfirmed) {
                  <button pfButton size="sm" (click)="askConfirm()" [loading]="confirmRubric.isPending()" [disabled]="busy() || dirty()" [attr.title]="dirty() ? 'Save your changes first.' : null">
                    {{ dirty() ? 'Save changes to confirm' : 'Confirm rubric' }}
                  </button>
                }
              </div>
            }
          </pf-card-footer>
        </pf-card>
      }
    }
  `,
})
export class RubricCard {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  readonly campaignId = input.required<string>();
  protected readonly date = date;
  protected readonly num = num;
  protected readonly errorMessage = errorMessage;
  protected readonly scrollIcon = LucideScrollText;
  protected readonly q = injectRubric(() => this.campaignId());
  private readonly refresh = injectRefreshCampaign(() => this.campaignId());
  protected readonly dirty = signal(false);

  protected readonly report = computed<Report>(() => (this.q.data()?.rubric?.quality_report ?? {}) as Report);
  protected readonly issues = computed(() => this.report().issues ?? []);
  protected readonly warnings = computed(() => [...(this.report().parse_warnings ?? []), ...(this.report().extract_warnings ?? [])]);

  /** The rubric decides whether the campaign can open, so refresh the whole campaign, not only this card. */
  protected put(view: RubricView): void {
    this.qc.setQueryData(campaignKeys.rubric(this.campaignId()), view);
    void this.refresh();
  }

  protected readonly upload = injectMutation(() => ({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append('file', file);
      return this.api.upload<RubricView>(`/campaigns/${this.campaignId()}/rubric`, form);
    },
    onSuccess: (v: RubricView) => {
      this.put(v);
      this.dirty.set(false);
      this.toast.success('Rubric uploaded. Check the criteria below, then confirm.');
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));
  protected readonly reparse = injectMutation(() => ({
    mutationFn: () => this.api.post<RubricView>(`/campaigns/${this.campaignId()}/rubric/reparse`),
    onSuccess: (v: RubricView) => {
      this.put(v);
      this.dirty.set(false);
      this.toast.success('The rubric was read again.');
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));
  protected readonly confirmRubric = injectMutation(() => ({
    mutationFn: () => this.api.post<RubricView>(`/campaigns/${this.campaignId()}/rubric/confirm`),
    onSuccess: (v: RubricView) => {
      this.put(v);
      this.toast.success('Rubric confirmed. The AI Judge will mark against this wording.');
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));
  protected readonly busy = computed(() => this.upload.isPending() || this.reparse.isPending() || this.confirmRubric.isPending());

  protected readonly fileError = signal<string | null>(null);

  protected async pickRubric(file: File): Promise<void> {
    const problem = checkUpload(file, { ...DOCUMENT_UPLOAD, what: 'rubric' });
    this.fileError.set(problem);
    if (problem) return;
    if (this.q.data()?.rubric?.status === 'confirmed') {
      const { confirmed } = await this.confirm.ask({
        title: 'Replace the confirmed rubric?',
        message: `${file.name} becomes a new version. You must check and confirm it again before the AI Judge can use it.`,
        confirmLabel: 'Replace rubric',
      });
      if (!confirmed) return;
    }
    this.upload.mutate(file);
  }

  protected async askReparse(): Promise<void> {
    const { confirmed } = await this.confirm.ask({
      title: 'Read the rubric again with AI?',
      message: 'The rubric text is sent to the AI model set up by your university. Any edits you have not confirmed are replaced by the new reading.',
      confirmLabel: 'Read again',
    });
    if (confirmed) this.reparse.mutate();
  }

  protected async askConfirm(): Promise<void> {
    const issues = this.issues().length;
    const message = ['The criteria and their wording are frozen as the text the AI Judge, the Pitch Coach and students all use. Students see the criteria from now on.'];
    if (issues > 0) message.push(`There ${issues === 1 ? 'is 1 point' : `are ${issues} points`} to review above. You can still confirm.`);
    const { confirmed } = await this.confirm.ask({ title: 'Confirm this rubric?', message, confirmLabel: 'Confirm rubric' });
    if (confirmed) this.confirmRubric.mutate();
  }
}

/* ----------------------------------------------------------------------------- brief */

@Component({
  selector: 'pf-brief-card',
  imports: [Badge, Card, CardBody, CardHeader, IconTile, EmptyState, Notice, PanelSkeleton, QueryError, FilePicker, QuoteBlock, LucideFileText, LucideDownload],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (q.isPending()) {
      <pf-panel-skeleton [rows]="2" />
    } @else if (q.isError()) {
      <pf-query-error [error]="q.error()" (retry)="q.refetch()" />
    } @else if (q.data(); as data) {
      <pf-card>
        <pf-card-header title="Assignment brief" description="The Pitch Coach explains this document to students. It never writes their pitch for them.">
          <pf-icon-tile icon><svg lucideFileText></svg></pf-icon-tile>
          @if (data.can_edit) {
            <pf-file-picker actions [label]="data.brief ? 'Replace brief' : 'Upload brief'" (picked)="pick($event)" [loading]="upload.isPending()" [variant]="data.brief ? 'secondary' : 'primary'" />
          }
        </pf-card-header>
        @if (fileError(); as problem) {
          <pf-notice tone="danger" class="mx-4 my-4 sm:mx-5" title="That file was not uploaded">{{ problem }}</pf-notice>
        }
        @if (!data.brief) {
          <pf-empty-state compact [icon]="bookIcon" title="No brief yet">Upload the assignment brief so the Pitch Coach can answer questions about it.</pf-empty-state>
        } @else {
          @let brief = data.brief;
          <pf-card-body class="space-y-4">
            <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-fg-muted">
              <span>Version {{ brief.version_no }}</span>
              <span aria-hidden="true">·</span>
              <span>{{ brief.source_filename ?? 'Typed in' }}</span>
              <span aria-hidden="true">·</span>
              <span>Uploaded {{ date(brief.uploaded_at) }}</span>
              @if (brief.status !== 'ready') {
                <pf-badge tone="warning">{{ brief.status }}</pf-badge>
              }
              @if (brief.download_url) {
                <a [href]="brief.download_url" download class="inline-flex items-center gap-1 font-medium text-link hover:underline">
                  <svg lucideDownload class="size-3.5" aria-hidden="true"></svg> Download original
                </a>
              }
            </div>
            <div>
              <div class="mb-2 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Sections the Coach can read</div>
              @if (sections().length === 0) {
                <p class="text-[13px] text-fg-muted">No headings were found, so the Coach reads the brief as one piece.</p>
              } @else {
                <ul class="divide-y divide-line rounded-[var(--r)] border border-line">
                  @for (s of sections(); track s.key; let i = $index) {
                    @let isOpen = openSection() === i;
                    <li>
                      <button
                        type="button"
                        (click)="openSection.set(isOpen ? null : i)"
                        [attr.aria-expanded]="isOpen"
                        class="flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-[13.5px] hover:bg-surface-2"
                      >
                        <span class="min-w-0 truncate font-medium">{{ s.heading }}</span>
                        <span class="num shrink-0 text-[12px] text-fg-subtle">{{ num(s.words) }} words</span>
                      </button>
                      @if (isOpen) {
                        <div class="px-3 pb-3">
                          <pf-quote tone="brief" [source]="'Brief, ' + s.headingLower">
                            <span class="whitespace-pre-line">{{ s.shown }}</span>
                          </pf-quote>
                        </div>
                      }
                    </li>
                  }
                </ul>
              }
            </div>
          </pf-card-body>
        }
      </pf-card>
    }
  `,
})
export class BriefCard {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  readonly campaignId = input.required<string>();
  protected readonly date = date;
  protected readonly num = num;
  protected readonly bookIcon = LucideBookOpenCheck;
  protected readonly q = injectBrief(() => this.campaignId());
  private readonly refresh = injectRefreshCampaign(() => this.campaignId());
  protected readonly openSection = signal<number | null>(null);

  protected readonly sections = computed(() => {
    const brief = this.q.data()?.brief;
    if (!brief) return [];
    return brief.sections.map((s, i) => {
      const text = brief.text.slice(s.char_start, s.char_end).trim();
      return {
        key: `${s.char_start}-${i}`,
        heading: s.heading ?? 'Introduction',
        headingLower: s.heading ?? 'introduction',
        words: text.split(/\s+/).filter(Boolean).length,
        shown: text.length > 1600 ? `${text.slice(0, 1600)}...` : text,
      };
    });
  });

  protected readonly upload = injectMutation(() => ({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append('file', file);
      return this.api.upload<BriefView>(`/campaigns/${this.campaignId()}/brief`, form);
    },
    onSuccess: (v: BriefView) => {
      this.qc.setQueryData(campaignKeys.brief(this.campaignId()), v);
      void this.refresh();
      this.openSection.set(null);
      this.toast.success('Assignment brief uploaded.');
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected readonly fileError = signal<string | null>(null);

  protected async pick(file: File): Promise<void> {
    const problem = checkUpload(file, { ...DOCUMENT_UPLOAD, what: 'assignment brief' });
    this.fileError.set(problem);
    if (problem) return;
    if (this.q.data()?.brief) {
      const { confirmed } = await this.confirm.ask({
        title: 'Replace the assignment brief?',
        message: 'The Pitch Coach will use the new brief from now on. Earlier versions are kept.',
        confirmLabel: 'Replace brief',
      });
      if (!confirmed) return;
    }
    this.upload.mutate(file);
  }
}

@Component({
  selector: 'pf-rubric-tab',
  imports: [Notice, RubricCard, BriefCard],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block space-y-5' },
  template: `
    <pf-notice tone="ai" title="Retrieval, not memory">
      The AI Judge does not mark from what it remembers. Every score must quote the confirmed rubric wording and the team's own proposal, taken from
      the stored text. A score without a quote that can be checked is held back and sent to you.
    </pf-notice>
    <pf-rubric-card [campaignId]="campaign().id" />
    <pf-brief-card [campaignId]="campaign().id" />
  `,
})
export class RubricTab {
  readonly campaign = input.required<CampaignDetail>();
}

