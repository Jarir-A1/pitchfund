import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LucideArchive, LucideArrowRight, LucideChartColumn, LucideCopy, LucideLock, LucideScale, LucideUndo2 } from '@lucide/angular';
import type { CampaignDetail, TransitionOption } from '../../core/queries/campaign';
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
  `,
})
export class ControlsTab {
  readonly campaign = input.required<CampaignDetail>();
  protected readonly kindBadge = KIND_BADGE;
  protected readonly lockIcon = LucideLock;
  protected readonly judgingHref = judgingHref;
  protected readonly t = injectTransitionAction(() => this.campaign().id);
  protected readonly options = computed(() => this.campaign().manage?.transitions ?? []);
  protected readonly judgingLocked = computed(() => ['draft', 'open', 'funding'].includes(this.campaign().status));
}
