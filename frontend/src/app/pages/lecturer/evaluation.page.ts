import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { injectQuery } from '@tanstack/angular-query';
import { LucideDownload, LucideLock } from '@lucide/angular';
import { Api, errorMessage } from '../../core/api';
import { injectCampaignEvents } from '../../core/events';
import { campaignKeys, type CampaignDetail } from '../../core/queries/campaign';
import { PRE_JUDGING, injectEvaluation } from '../../core/queries/judging';
import { EvaluationRunPanel } from '../../features/evaluation/run-panel';
import { ConsistencySection, LengthSection, OrderSection } from '../../features/evaluation/run-studies';
import { AgreementSection, CitationSection, FairnessSection, RetrievalSection } from '../../features/evaluation/review-studies';
import { injectCrumbs } from '../../shell/shell-state';
import { Button } from '../../ui/button';
import { Card } from '../../ui/card';
import { EmptyState, Notice, Skeleton } from '../../ui/feedback';
import { Tabs, type TabItem } from '../../ui/menu';
import { PageHeader } from '../../ui/page';

const TABS: TabItem[] = [
  { value: 'consistency', label: 'Consistency' },
  { value: 'order', label: 'Order bias' },
  { value: 'length', label: 'Length bias' },
  { value: 'citations', label: 'Citations' },
  { value: 'agreement', label: 'Agreement' },
  { value: 'fairness', label: 'Fairness' },
  { value: 'retrieval', label: 'Retrieval' },
];

@Component({
  selector: 'pf-evaluation-page',
  imports: [
    RouterLink,
    LucideDownload,
    Button,
    Card,
    EmptyState,
    Notice,
    Skeleton,
    Tabs,
    PageHeader,
    EvaluationRunPanel,
    ConsistencySection,
    OrderSection,
    LengthSection,
    CitationSection,
    AgreementSection,
    FairnessSection,
    RetrievalSection,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-page-header
      title="Evaluation lab"
      description="Tests whether the AI Judge is consistent, unbiased and faithful to its evidence. Each study states what counts as a failure."
    >
      <a actions pfButton variant="secondary" [href]="'/api/campaigns/' + id() + '/evaluation/export.zip'" download [disabled]="!evaluation.data()">
        <svg lucideDownload></svg>Export data (ZIP)
      </a>
    </pf-page-header>

    @if (campaign.isLoading() || (!locked() && evaluation.isLoading())) {
      <div class="space-y-4">
        <pf-skeleton class="h-12 w-full" />
        <pf-skeleton class="h-72 w-full" />
      </div>
    }

    @if (campaign.isError()) {
      <pf-notice tone="danger" title="This campaign could not be loaded">
        {{ errorMessage(campaign.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="campaign.refetch()">Try again</button>
      </pf-notice>
    }

    @if (locked()) {
      <pf-card>
        <pf-empty-state [icon]="lockIcon" title="The lab opens when submissions are locked">
          The studies run the AI Judge on the final proposals, so they are available once the campaign is locked.
          <a action pfButton [routerLink]="base()" [queryParams]="{ tab: 'controls' }">Go to campaign controls</a>
        </pf-empty-state>
      </pf-card>
    }

    @if (evaluation.isError() && !locked()) {
      <pf-notice tone="danger" title="The evaluation could not be loaded">
        {{ errorMessage(evaluation.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="evaluation.refetch()">Try again</button>
      </pf-notice>
    }

    @if (evaluation.data(); as summary) {
      <div class="space-y-5">
        @if (readOnly()) {
          <pf-notice tone="info" title="This campaign is archived">The lab is read-only now. You can still read every result and export the data.</pf-notice>
        }

        @if (!readOnly()) {
          <pf-evaluation-run-panel [cid]="id()" [summary]="summary" />
        }

        <div>
          <pf-tabs [items]="tabs" [(value)]="tab" />
          <div role="tabpanel" [attr.aria-labelledby]="'tab-' + tab()" class="pt-5">
            @switch (tab()) {
              @case ('consistency') {
                <pf-consistency-section [summary]="summary" />
              }
              @case ('order') {
                <pf-order-section [summary]="summary" />
              }
              @case ('length') {
                <pf-length-section [summary]="summary" />
              }
              @case ('citations') {
                <pf-citation-section [cid]="id()" [summary]="summary" [readOnly]="readOnly()" />
              }
              @case ('agreement') {
                <pf-agreement-section [cid]="id()" [summary]="summary" [readOnly]="readOnly()" />
              }
              @case ('fairness') {
                <pf-fairness-section [summary]="summary" />
              }
              @case ('retrieval') {
                <pf-retrieval-section [summary]="summary" />
              }
            }
          </div>
        </div>
      </div>
    }
  `,
})
export class EvaluationPage {
  private readonly api = inject(Api);
  readonly id = input.required<string>();
  protected readonly tabs = TABS;
  protected readonly errorMessage = errorMessage;
  protected readonly lockIcon = LucideLock;
  protected readonly tab = signal('consistency');
  protected readonly events = injectCampaignEvents(this.id);
  protected readonly campaign = injectQuery(() => ({
    queryKey: campaignKeys.detail(this.id()),
    queryFn: () => this.api.get<CampaignDetail>(`/campaigns/${this.id()}`),
    enabled: !!this.id(),
  }));
  protected readonly status = computed(() => this.campaign.data()?.status);
  protected readonly locked = computed(() => !!this.status() && PRE_JUDGING.includes(this.status()!));
  protected readonly evaluation = injectEvaluation(this.id, () => !!this.status() && !this.locked());
  /** The backend records marks and verdicts only while locked, in review or published. An archived campaign is read-only. */
  protected readonly readOnly = computed(() => this.status() === 'archived');
  protected readonly base = computed(() => `/lecturer/campaigns/${this.id()}`);

  constructor() {
    injectCrumbs(() => [
      { label: 'Campaigns', href: '/lecturer' },
      { label: this.campaign.data()?.title ?? 'Campaign', href: this.base() },
      { label: 'Judging', href: `${this.base()}/judging` },
      { label: 'Evaluation lab' },
    ]);
  }
}
