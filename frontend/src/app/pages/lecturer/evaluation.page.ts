import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { injectQuery } from '@tanstack/angular-query';
import { LucideDownload, LucideLock } from '@lucide/angular';
import { Api, errorMessage } from '../../core/api';
import { injectCampaignEvents } from '../../core/events';
import { campaignKeys, type CampaignDetail } from '../../core/queries/campaign';
import { PRE_JUDGING, injectEvaluation } from '../../core/queries/judging';
import { BlindMarkingPanel } from '../../features/evaluation/blind-marking';
import { EVALUATION_DASHBOARD } from '../../features/evaluation/dashboard';
import { injectCrumbs } from '../../shell/shell-state';
import { Button } from '../../ui/button';
import { Card } from '../../ui/card';
import { EmptyState, Notice, Skeleton } from '../../ui/feedback';
import { PageHeader } from '../../ui/page';

/**
 * The evaluation lab: can the AI Judge be trusted? One dashboard with three checks
 * (consistency, evidence, agreement with the lecturer), the run control, and blind marking.
 */
@Component({
  selector: 'pf-evaluation-page',
  imports: [RouterLink, LucideDownload, Button, Card, EmptyState, Notice, Skeleton, PageHeader, BlindMarkingPanel, ...EVALUATION_DASHBOARD],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-page-header title="Evaluation lab" description="Three checks on the AI Judge, each with a clear pass mark.">
      <a actions pfButton variant="secondary" [href]="'/api/campaigns/' + id() + '/evaluation/export.zip'" download [disabled]="!evaluation.data()">
        <svg lucideDownload></svg>Export data (ZIP)
      </a>
    </pf-page-header>

    @if (campaign.isLoading() || (!locked() && evaluation.isLoading())) {
      <div class="space-y-4">
        <pf-skeleton class="h-24 w-full" />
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
          The checks judge the final proposals, so they are available once the campaign is locked.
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
        <pf-eval-overview [summary]="summary" />
        @if (!readOnly()) {
          <pf-eval-run [cid]="id()" [summary]="summary" />
        }
        <div class="grid gap-5 lg:grid-cols-3">
          <pf-consistency-check [summary]="summary" />
          <pf-evidence-check [summary]="summary" />
          <pf-agreement-check [summary]="summary" (mark)="showMarking()" />
        </div>
        <pf-blind-marking id="blind-marking" class="scroll-mt-24" [cid]="id()" [readOnly]="readOnly()" />
      </div>
    }
  `,
})
export class EvaluationPage {
  private readonly api = inject(Api);
  readonly id = input.required<string>();
  protected readonly errorMessage = errorMessage;
  protected readonly lockIcon = LucideLock;
  protected readonly events = injectCampaignEvents(this.id);
  protected readonly campaign = injectQuery(() => ({
    queryKey: campaignKeys.detail(this.id()),
    queryFn: () => this.api.get<CampaignDetail>(`/campaigns/${this.id()}`),
    enabled: !!this.id(),
  }));
  protected readonly status = computed(() => this.campaign.data()?.status);
  protected readonly locked = computed(() => !!this.status() && PRE_JUDGING.includes(this.status()!));
  protected readonly evaluation = injectEvaluation(this.id, () => !!this.status() && !this.locked());
  /** Marks are recorded only while locked, in review or published. An archived campaign is read-only. */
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

  protected showMarking(): void {
    document.getElementById('blind-marking')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
}
