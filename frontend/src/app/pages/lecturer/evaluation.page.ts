import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { injectQuery } from '@tanstack/angular-query';
import { LucideDownload, LucideLock } from '@lucide/angular';
import { Api, errorMessage } from '../../core/api';
import { injectCampaignEvents } from '../../core/events';
import { campaignKeys, type CampaignDetail } from '../../core/queries/campaign';
import { PRE_JUDGING, injectEvaluation } from '../../core/queries/judging';
import { ConsistencySection, LengthSection, OrderSection } from '../../features/evaluation/run-studies';
import { AgreementSection, CitationSection, FairnessSection, RetrievalSection } from '../../features/evaluation/review-studies';
import { injectCrumbs } from '../../shell/shell-state';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { Meter } from '../../ui/data';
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

const PURPOSE: Record<string, string> = {
  consistency: 'Consistency study',
  order_probe: 'Order study',
  length_probe: 'Length study',
};

@Component({
  selector: 'pf-evaluation-page',
  imports: [
    RouterLink,
    LucideDownload,
    Badge,
    Button,
    Card,
    CardBody,
    CardHeader,
    Meter,
    EmptyState,
    Notice,
    Skeleton,
    Tabs,
    PageHeader,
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
      description="Tests whether the AI Judge is consistent, fair and honest about its evidence. Each study says what counts as a failure."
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

        @if (summary.running.length > 0) {
          <pf-card>
            <pf-card-header title="Studies in progress" description="Each study is a set of judging runs. This page updates by itself." />
            <pf-card-body class="space-y-3">
              @for (r of summary.running; track r.run_id) {
                <div class="space-y-1">
                  <div class="flex flex-wrap items-center gap-2 text-[13px]">
                    <span class="font-medium">{{ purpose[r.purpose] ?? r.purpose }}</span>
                    @if (r.condition_label) {
                      <span class="text-fg-muted">{{ r.condition_label }}</span>
                    }
                    <pf-badge [tone]="r.status === 'waiting_for_model' ? 'warning' : 'ai'" [live]="r.status === 'running'">
                      {{ r.status === 'waiting_for_model' ? 'Waiting for the AI provider' : r.status === 'queued' ? 'Queued' : 'Running' }}
                    </pf-badge>
                  </div>
                  <pf-meter [value]="r.completed_tasks" [max]="r.total_tasks > 1 ? r.total_tasks : 1" tone="ai" size="sm" [label]="(purpose[r.purpose] ?? r.purpose) + ' progress'" />
                  @if (r.status_message) {
                    <p class="text-[12.5px] text-fg-subtle">{{ r.status_message }}</p>
                  }
                </div>
              }
            </pf-card-body>
          </pf-card>
        }

        <div>
          <pf-tabs [items]="tabs" [(value)]="tab" />
          <div role="tabpanel" [attr.aria-labelledby]="'tab-' + tab()" class="pt-5">
            @switch (tab()) {
              @case ('consistency') {
                <pf-consistency-section [cid]="id()" [summary]="summary" />
              }
              @case ('order') {
                <pf-order-section [cid]="id()" [summary]="summary" />
              }
              @case ('length') {
                <pf-length-section [cid]="id()" [summary]="summary" />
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
  protected readonly purpose = PURPOSE;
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
