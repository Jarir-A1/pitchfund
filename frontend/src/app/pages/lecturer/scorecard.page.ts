import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { injectQuery } from '@tanstack/angular-query';
import { LucideArrowLeft } from '@lucide/angular';
import { Api, errorMessage } from '../../core/api';
import { injectCampaignEvents } from '../../core/events';
import { num } from '../../core/format';
import { campaignKeys, type CampaignDetail } from '../../core/queries/campaign';
import { injectScorecard } from '../../core/queries/judging';
import { CriterionCard } from '../../features/judging/criterion-card';
import { injectCrumbs } from '../../shell/shell-state';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody } from '../../ui/card';
import { Stat, StatRow } from '../../ui/data';
import { Notice, Skeleton } from '../../ui/feedback';
import { TeamMark } from '../../ui/identity';
import { PageHeader } from '../../ui/page';

@Component({
  selector: 'pf-scorecard-page',
  imports: [RouterLink, LucideArrowLeft, Badge, Button, Card, CardBody, Stat, StatRow, Notice, Skeleton, TeamMark, PageHeader, CriterionCard],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-page-header description="Check each score against the evidence. The rubric quote and the proposal quote sit side by side, with the passage shown in context.">
      @if (card.data(); as d) {
        <pf-badge eyebrow tone="outline">{{ d.team_code }}</pf-badge>
      }
      <span titleExtra class="flex items-center gap-3">
        @if (card.data(); as d) {
          <pf-team-mark [name]="d.team_name" [code]="d.team_code" size="md" />
        }
        {{ card.data()?.team_name ?? 'Team scorecard' }}
      </span>
      <a actions pfButton variant="secondary" [routerLink]="base() + '/judging'"><svg lucideArrowLeft></svg>Back to results</a>
    </pf-page-header>

    @if (card.isLoading()) {
      <div class="space-y-4">
        <pf-skeleton class="h-20 w-full" />
        <pf-skeleton class="h-64 w-full" />
        <pf-skeleton class="h-64 w-full" />
      </div>
    }
    @if (card.isError()) {
      <pf-notice tone="danger" title="The scorecard could not be loaded">
        {{ errorMessage(card.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="card.refetch()">Try again</button>
      </pf-notice>
    }

    @if (card.data(); as data) {
      <div class="space-y-4">
        @if (!canEdit() && campaign.data(); as c) {
          <pf-notice tone="neutral">Scores can be overridden while the campaign is in review. It is now {{ c.status_label?.toLowerCase() }}.</pf-notice>
        }
        @if (data.run_is_stale) {
          <pf-notice tone="warning">Investing was reopened after this run. These scores may be out of date. Run the AI Judge again.</pf-notice>
        }
        @if (!data.run_id) {
          <pf-notice tone="neutral">This team has not been judged yet.</pf-notice>
        }

        <pf-card>
          <pf-card-body>
            <pf-stat-row>
              <pf-stat label="Rubric score" [value]="data.rubric_score === null ? '—' : num(data.rubric_score, 1)" hint="Out of 100" tone="primary" />
              <pf-stat label="Verified" [value]="verified() + ' of ' + data.criteria.length" hint="Criteria with matching quotes" tone="funding" />
              <pf-stat label="To mark by hand" [value]="escalated()" [tone]="escalated() ? 'danger' : 'default'" [hint]="escalated() ? 'Escalated criteria' : 'Nothing left to mark'" />
              <pf-stat
                label="Proposal version"
                [value]="data.submission_version ? 'v' + data.submission_version : '—'"
                [hint]="data.is_complete ? 'Scorecard complete' : 'Scorecard incomplete'"
              />
            </pf-stat-row>
          </pf-card-body>
        </pf-card>

        @for (c of data.criteria; track c.criterion_id) {
          <pf-criterion-card [campaignId]="id()" [teamId]="teamId()" [criterion]="c" [canEdit]="canEdit()" />
        }
      </div>
    }
  `,
})
export class ScorecardPage {
  private readonly api = inject(Api);
  readonly id = input.required<string>();
  readonly teamId = input.required<string>();
  protected readonly num = num;
  protected readonly errorMessage = errorMessage;
  protected readonly events = injectCampaignEvents(this.id);
  protected readonly campaign = injectQuery(() => ({
    queryKey: campaignKeys.detail(this.id()),
    queryFn: () => this.api.get<CampaignDetail>(`/campaigns/${this.id()}`),
    enabled: !!this.id(),
  }));
  protected readonly card = injectScorecard(this.id, this.teamId);
  protected readonly base = computed(() => `/lecturer/campaigns/${this.id()}`);
  protected readonly canEdit = computed(() => this.campaign.data()?.status === 'review');
  protected readonly escalated = computed(() => this.card.data()?.criteria.filter((c) => c.status === 'escalated' && !c.overridden).length ?? 0);
  protected readonly verified = computed(() => this.card.data()?.criteria.filter((c) => c.status === 'verified').length ?? 0);

  constructor() {
    injectCrumbs(() => [
      { label: 'Campaigns', href: '/lecturer' },
      { label: this.campaign.data()?.title ?? 'Campaign', href: this.base() },
      { label: 'Judging', href: `${this.base()}/judging` },
      { label: this.card.data()?.team_name ?? 'Team' },
    ]);
  }
}
