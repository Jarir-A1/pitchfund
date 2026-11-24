import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { QueryClient, injectMutation, injectQuery } from '@tanstack/angular-query';
import { LucideFlaskConical, LucideLock, LucideMegaphone, LucideShieldAlert, LucideUndo2 } from '@lucide/angular';
import { Api, errorMessage } from '../../core/api';
import { injectCampaignEvents } from '../../core/events';
import { campaignKeys, type CampaignDetail } from '../../core/queries/campaign';
import {
  PRE_JUDGING,
  injectIntegrityCount,
  injectJudging,
  injectJudgingMutation,
  injectPublishedResults,
  judgingApi,
} from '../../core/queries/judging';
import { ToastService } from '../../core/toast';
import { Podium, PublishDialog, ScoreComposition, TrustCard } from '../../features/judging/cards';
import { ResultsTable } from '../../features/judging/results-table';
import { RunPanel } from '../../features/judging/run-panel';
import { injectCrumbs } from '../../shell/shell-state';
import { StatusBadge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { ConfirmService } from '../../ui/dialog';
import { EmptyState, Notice, Skeleton } from '../../ui/feedback';
import { PageHeader, Split } from '../../ui/page';

@Component({
  selector: 'pf-judging-page',
  imports: [
    RouterLink,
    LucideFlaskConical,
    LucideMegaphone,
    LucideUndo2,
    StatusBadge,
    Button,
    Card,
    CardBody,
    CardHeader,
    EmptyState,
    Notice,
    Skeleton,
    PageHeader,
    Split,
    RunPanel,
    ResultsTable,
    ScoreComposition,
    TrustCard,
    Podium,
    PublishDialog,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-page-header
      title="Judging"
      description="The AI Judge scores each proposal against your rubric and quotes its evidence. You review the evidence, adjust the awards, then publish."
    >
      @if (status()) {
        <pf-status-badge eyebrow [status]="status()!" />
      }
      <a actions pfButton variant="secondary" [routerLink]="base() + '/evaluation'"><svg lucideFlaskConical></svg>Evaluation lab</a>
    </pf-page-header>

    @if (campaign.isLoading()) {
      <pf-skeleton class="h-40 w-full" />
    } @else if (campaign.isError()) {
      <pf-notice tone="danger" title="This campaign could not be loaded">
        {{ errorMessage(campaign.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="campaign.refetch()">Try again</button>
      </pf-notice>
    } @else if (locked()) {
      <pf-card>
        <pf-empty-state [icon]="lockIcon" title="Judging opens when submissions are locked">
          This campaign is in the {{ campaign.data()?.status_label?.toLowerCase() ?? status() }} stage. Teams can still change their proposals and investors can still
          fund. Lock the campaign when you are ready for the AI Judge to read the final proposals.
          <a action pfButton [routerLink]="base()" [queryParams]="{ tab: 'controls' }">Go to campaign controls</a>
        </pf-empty-state>
      </pf-card>
    } @else if (judging.data(); as overview) {
      <div class="space-y-5">
        @if (!published()) {
          <pf-run-panel [campaignId]="id()" [overview]="overview" [liveMessage]="liveMessage()" [hasResults]="overview.proposals.length > 0" />
        }

        @if (canStartReview()) {
          <pf-notice tone="primary" title="The AI Judge has finished. Start your review.">
            In review you check every quotation, mark the criteria the AI could not evidence, override scores with a reason and choose the awards.
            Submissions stay frozen.
            <button action pfButton size="sm" [loading]="startReview.isPending()" (click)="startReview.mutate()">Start review</button>
          </pf-notice>
        }

        @if (published() && results.data(); as r) {
          <pf-podium [podium]="r.podium" />
        }

        @if (overview.proposals.length === 0) {
          @if (!published()) {
            <pf-card>
              <pf-empty-state [icon]="flaskIcon" compact title="No results yet">Run the AI Judge to see scores and proposed awards here.</pf-empty-state>
            </pf-card>
          }
        } @else {
          <pf-split>
            <ng-container main>
              <pf-results-table [campaignId]="id()" [rows]="overview.proposals" [editable]="status() === 'review'" [scoringMode]="overview.scoring_mode" />
              <pf-score-composition [overview]="overview" />
            </ng-container>
            <ng-container aside>
              @if (overview.trust; as trust) {
                <pf-trust-card [trust]="trust" />
              }
              @if (status() === 'review') {
                @if (flagged() > 0) {
                  <pf-notice tone="warning" [icon]="shieldIcon" title="Possible reciprocal funding">
                    {{ flagged() }} {{ flagged() === 1 ? 'pair of teams' : 'pairs of teams' }} invested in each other. Funding counts toward the composite, so read
                    the integrity tab first.
                    <a action pfButton size="sm" variant="secondary" [routerLink]="base()" [queryParams]="{ tab: 'integrity' }">View</a>
                  </pf-notice>
                }
                <pf-card>
                  <pf-card-header title="Publish the results" description="Students and investors see the final awards." />
                  <pf-card-body class="space-y-3">
                    @if (overview.publish_problems.length > 0) {
                      <pf-notice tone="warning" title="Not ready to publish">
                        <ul class="list-disc space-y-0.5 pl-4">
                          @for (p of overview.publish_problems; track p) {
                            <li>{{ p }}</li>
                          }
                        </ul>
                      </pf-notice>
                    }
                    <button pfButton block [disabled]="!overview.can_publish" (click)="publishOpen.set(true)"><svg lucideMegaphone></svg>Confirm and publish</button>
                  </pf-card-body>
                </pf-card>
                <pf-publish-dialog [campaignId]="id()" [rows]="overview.proposals" [(open)]="publishOpen" [integrityFlags]="itemsToReview()" />
              }
              @if (status() === 'published') {
                <pf-card>
                  <pf-card-header title="Need to change something?" description="Revising reopens the results for review. Participants will not see them until you publish again." />
                  <pf-card-body>
                    <button pfButton variant="secondary" block [loading]="revise.isPending()" (click)="askRevise()"><svg lucideUndo2></svg>Revise results</button>
                  </pf-card-body>
                </pf-card>
              }
            </ng-container>
          </pf-split>
        }
      </div>
    } @else if (judging.isError()) {
      <pf-notice tone="danger" title="Judging could not be loaded">
        {{ errorMessage(judging.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="judging.refetch()">Try again</button>
      </pf-notice>
    } @else {
      <div class="space-y-5">
        <pf-skeleton class="h-44 w-full" />
        <pf-skeleton class="h-72 w-full" />
      </div>
    }
  `,
})
export class JudgingPage {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);

  readonly id = input.required<string>();
  protected readonly errorMessage = errorMessage;
  protected readonly lockIcon = LucideLock;
  protected readonly flaskIcon = LucideFlaskConical;
  protected readonly shieldIcon = LucideShieldAlert;
  protected readonly liveMessage = signal<string | null>(null);
  protected readonly publishOpen = signal(false);

  protected readonly campaign = injectQuery(() => ({
    queryKey: campaignKeys.detail(this.id()),
    queryFn: () => this.api.get<CampaignDetail>(`/campaigns/${this.id()}`),
    enabled: !!this.id(),
  }));
  protected readonly status = computed(() => this.campaign.data()?.status);
  protected readonly locked = computed(() => !!this.status() && PRE_JUDGING.includes(this.status()!));
  protected readonly published = computed(() => this.status() === 'published' || this.status() === 'archived');
  protected readonly judging = injectJudging(this.id, () => !!this.status() && !this.locked());
  protected readonly results = injectPublishedResults(this.id, this.published);
  protected readonly integrity = injectIntegrityCount(this.id, () => this.status() === 'review');
  protected readonly flagged = computed(() => this.integrity.data()?.reciprocity.flagged_count ?? 0);
  protected readonly itemsToReview = computed(() => this.integrity.data()?.items_to_review ?? 0);
  protected readonly base = computed(() => `/lecturer/campaigns/${this.id()}`);
  /** Trust the backend's own check: after a reopen the scores shown can come from an out-of-date run. */
  protected readonly canStartReview = computed(() => {
    const move = this.campaign.data()?.manage?.transitions.find((t) => t.to === 'review');
    return this.status() === 'locked' && !!move?.allowed;
  });

  protected readonly revise = injectJudgingMutation(this.id, (api, reason: string) => judgingApi.revise(api, this.id(), reason), {
    success: 'The results are open for review again.',
  });

  /** locked -> review: the lecturer starts auditing the cited evidence (IR Figure 3). */
  protected readonly startReview = injectMutation(() => ({
    mutationFn: () => this.api.post(`/campaigns/${this.id()}/transition`, { to: 'review' }),
    onSuccess: async () => {
      await this.qc.invalidateQueries();
      this.toast.success('Review started', { description: 'You can now mark escalated criteria, override scores and choose the awards.' });
    },
    onError: (err: Error) => this.toast.error(errorMessage(err)),
  }));

  protected readonly events = injectCampaignEvents(this.id, (e) => {
    if (e.type === 'judge_progress') {
      const m = e.data['message'];
      this.liveMessage.set(typeof m === 'string' ? m : null);
    }
  });

  constructor() {
    injectCrumbs(() => [
      { label: 'Campaigns', href: '/lecturer' },
      { label: this.campaign.data()?.title ?? 'Campaign', href: this.base() },
      { label: 'Judging' },
    ]);
  }

  protected async askRevise(): Promise<void> {
    const r = await this.confirm.ask({
      title: 'Revise the published results?',
      message: 'The results go back to review and are hidden from participants until you publish again. This is recorded in the audit log.',
      confirmLabel: 'Revise results',
      requireReason: { label: 'Reason for the revision', placeholder: 'For example: a score was marked by hand after an appeal.' },
    });
    if (r.confirmed && r.reason) this.revise.mutate(r.reason);
  }
}
