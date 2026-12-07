import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { QueryClient } from '@tanstack/angular-query';
import {
  LucideArchive,
  LucideArrowRight,
  LucideChartColumn,
  LucideCopy,
  LucideLock,
  LucideScale,
  LucideTrash2,
  LucideUndo2,
} from '@lucide/angular';
import { Api, errorMessage } from '../../core/api';
import type { CampaignDeleted, CampaignDeletionPreview, CampaignDetail, TransitionOption } from '../../core/queries/campaign';
import { ToastService } from '../../core/toast';
import { ConfirmService } from '../../ui/dialog';
import { Badge, type BadgeTone } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { Notice } from '../../ui/feedback';
import { judgingHref } from './paths';
import { injectTransitionAction } from './transitions';

const KIND_BADGE: Record<TransitionOption['kind'], { label: string; tone: BadgeTone }> = {
  advance: { label: 'Next stage', tone: 'primary' },
  reopen: { label: 'Go back', tone: 'warning' },
  archive: { label: 'Final', tone: 'danger' },
};

@Component({
  selector: 'pf-controls-tab',
  imports: [
    RouterLink,
    Badge,
    Button,
    Card,
    CardBody,
    CardHeader,
    Notice,
    LucideArchive,
    LucideArrowRight,
    LucideChartColumn,
    LucideCopy,
    LucideLock,
    LucideScale,
    LucideTrash2,
    LucideUndo2,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block space-y-5' },
  template: `
    <pf-card>
      <pf-card-header title="Lifecycle" [description]="campaign().status_description" />
      @if (options().length === 0) {
        <pf-card-body>
          <p class="text-[13.5px] text-fg-muted">
            {{ campaign().status === 'archived' ? 'This campaign is archived. There is nothing more to change.' : 'No stage changes are available right now.' }}
          </p>
        </pf-card-body>
      } @else {
        <ul class="divide-y divide-line">
          @for (o of options(); track o.to) {
            <li class="flex flex-col gap-3 px-4 py-4 sm:flex-row sm:items-start sm:justify-between sm:px-5">
              <div class="min-w-0 space-y-1.5">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="text-[14px] font-medium">{{ o.label }}</span>
                  <pf-badge [tone]="kindBadge[o.kind].tone">{{ kindBadge[o.kind].label }}</pf-badge>
                  @if (o.requires_reason) {
                    <pf-badge tone="outline">Needs a reason</pf-badge>
                  }
                </div>
                @if (o.problems?.length) {
                  <ul class="list-disc space-y-0.5 pl-5 text-[13px] text-danger">
                    @for (p of o.problems; track p) {
                      <li>{{ p }}</li>
                    }
                  </ul>
                }
                @if (o.warnings?.length) {
                  <ul class="list-disc space-y-0.5 pl-5 text-[13px] text-fg-muted">
                    @for (p of o.warnings; track p) {
                      <li>{{ p }}</li>
                    }
                  </ul>
                }
              </div>
              <button
                pfButton
                class="shrink-0"
                [variant]="o.kind === 'archive' ? 'danger' : o.kind === 'reopen' ? 'secondary' : 'primary'"
                [disabled]="!o.allowed || t.pending()"
                [loading]="t.pending()"
                (click)="t.run(o)"
              >
                @if (o.kind === 'archive') {
                  <svg lucideArchive></svg>
                } @else if (o.kind === 'reopen') {
                  <svg lucideUndo2></svg>
                } @else {
                  <svg lucideArrowRight></svg>
                }
                {{ o.label }}
              </button>
            </li>
          }
        </ul>
      }
    </pf-card>

    <pf-card>
      <pf-card-header title="Judging and awards" description="The AI Judge proposes scores with quoted evidence. You confirm every award.">
        <svg icon lucideScale class="size-4 text-fg-subtle" aria-hidden="true"></svg>
      </pf-card-header>
      <pf-card-body class="space-y-4">
        @if (judgingLocked()) {
          <pf-notice tone="info" [icon]="lockIcon" title="Judging unlocks when you lock the campaign">
            Close and lock submissions first. Nothing is scored while teams can still change their work.
          </pf-notice>
        }
        <div class="flex flex-wrap gap-2">
          <a pfButton [variant]="judgingLocked() ? 'secondary' : 'primary'" [routerLink]="judgingHref(campaign().id)">
            @if (judgingLocked()) {
              <svg lucideLock></svg>
            } @else {
              <svg lucideScale></svg>
            }
            Open judging
          </a>
          <a pfButton variant="secondary" [routerLink]="'/lecturer/campaigns/' + campaign().id + '/evaluation'"><svg lucideChartColumn></svg>Evaluation lab</a>
        </div>
      </pf-card-body>
    </pf-card>

    <pf-card>
      <pf-card-header title="Start a new cohort" description="Copy this campaign's rules, rubric and brief into a new draft.">
        <svg icon lucideCopy class="size-4 text-fg-subtle" aria-hidden="true"></svg>
      </pf-card-header>
      <pf-card-body class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <p class="max-w-[60ch] text-[13.5px] text-fg-muted">Teams, investors, funding and results are not copied. This campaign stays exactly as it is.</p>
        <button pfButton variant="secondary" (click)="t.startNewCohort()"><svg lucideCopy></svg>Start a new cohort</button>
      </pf-card-body>
    </pf-card>

    <pf-card class="border-danger-line">
      <pf-card-header title="Delete this campaign" description="Permanently removes the campaign and everything in it.">
        <svg icon lucideTrash2 class="size-4 text-danger" aria-hidden="true"></svg>
      </pf-card-header>
      <pf-card-body class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <p class="max-w-[62ch] text-[13.5px] text-fg-muted">
          Teams, uploaded files, investments, AI scores and results are deleted and cannot be recovered. Student and investor
          accounts stay. The audit log keeps a record that the campaign existed and who deleted it.
        </p>
        <button pfButton variant="danger" class="shrink-0" [loading]="deleting()" (click)="deleteCampaign()"><svg lucideTrash2></svg>Delete campaign</button>
      </pf-card-body>
    </pf-card>
  `,
})
export class ControlsTab {
  private readonly api = inject(Api);
  private readonly confirm = inject(ConfirmService);
  private readonly toast = inject(ToastService);
  private readonly router = inject(Router);
  private readonly queryClient = inject(QueryClient);
  readonly campaign = input.required<CampaignDetail>();
  protected readonly deleting = signal(false);
  protected readonly kindBadge = KIND_BADGE;
  protected readonly lockIcon = LucideLock;
  protected readonly judgingHref = judgingHref;
  protected readonly t = injectTransitionAction(() => this.campaign().id);
  protected readonly options = computed(() => this.campaign().manage?.transitions ?? []);
  protected readonly judgingLocked = computed(() => ['draft', 'open', 'funding'].includes(this.campaign().status));

  /** Shows exactly what will be removed, asks for the title when students' work is at stake, then deletes. */
  protected async deleteCampaign(): Promise<void> {
    const id = this.campaign().id;
    this.deleting.set(true);
    try {
      const p = await this.api.get<CampaignDeletionPreview>(`/campaigns/${id}/deletion-preview`);
      const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
      const removed = [
        p.teams > 0 ? `${plural(p.teams, 'team', 'teams')} and ${plural(p.submissions, 'uploaded submission', 'uploaded submissions')}` : '',
        p.students > 0 ? `The team places of ${plural(p.students, 'student', 'students')} (their accounts stay)` : '',
        p.investors > 0 ? `The wallets of ${plural(p.investors, 'invited investor', 'invited investors')} (their accounts stay)` : '',
        p.investments > 0 ? plural(p.investments, 'investment', 'investments') : '',
      ].filter(Boolean);
      const { confirmed, typed } = await this.confirm.ask({
        title: `Delete "${p.title}"?`,
        message: removed.length
          ? 'This permanently deletes the campaign and cannot be undone. It removes:'
          : 'This permanently deletes the campaign and cannot be undone. Nobody has joined it yet.',
        points: removed.length ? [...removed, 'The rubric, brief, AI scores, evaluation results and awards'] : undefined,
        requireMatch: p.confirmation_required ? { label: 'Type the campaign title to confirm', expected: p.title } : undefined,
        confirmLabel: 'Delete permanently',
        tone: 'danger',
      });
      if (!confirmed) return;
      const done = await this.api.delete<CampaignDeleted>(`/campaigns/${id}`, { confirm_title: typed ?? null });
      this.queryClient.removeQueries({ queryKey: ['campaign', id] });
      await this.queryClient.invalidateQueries({ queryKey: ['campaigns'] });
      this.toast.success(`"${done.title}" was deleted.`);
      await this.router.navigateByUrl('/lecturer');
    } catch (err) {
      this.toast.error(errorMessage(err));
    } finally {
      this.deleting.set(false);
    }
  }
}
