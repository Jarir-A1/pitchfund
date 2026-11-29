import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { LucideArrowRight, LucideCalendarDays, LucideScale, LucideTrophy } from '@lucide/angular';
import { ApiError } from '../../core/api';
import { injectCampaignEvents } from '../../core/events';
import { date } from '../../core/format';
import { injectCampaign } from '../../core/queries/campaign';
import { pluralize } from '../../core/utils';
import { AuditTab } from '../../features/campaign/audit-tab';
import { QueryError } from '../../features/campaign/common';
import { ControlsTab } from '../../features/campaign/controls-tab';
import { IntegrityTab } from '../../features/campaign/integrity-tab';
import { InvestorsTab } from '../../features/campaign/investors-tab';
import { LifecycleStepper } from '../../features/campaign/lifecycle-stepper';
import { OverviewTab } from '../../features/campaign/overview-tab';
import { CAMPAIGN_TABS, judgingHref, type CampaignTab } from '../../features/campaign/paths';
import { RubricTab } from '../../features/campaign/rubric-tab';
import { SettingsTab } from '../../features/campaign/settings-tab';
import { TeamsTab } from '../../features/campaign/teams-tab';
import { injectTransitionAction } from '../../features/campaign/transitions';
import { injectCrumbs } from '../../shell/shell-state';
import { Badge, StatusBadge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody } from '../../ui/card';
import { Notice, Skeleton } from '../../ui/feedback';
import { Tabs, type TabItem } from '../../ui/menu';
import { PageHeader } from '../../ui/page';

const TAB_LABELS: Record<CampaignTab, string> = {
  overview: 'Overview',
  teams: 'Teams',
  investors: 'Investors',
  rubric: 'Rubric and brief',
  settings: 'Settings',
  integrity: 'Integrity',
  audit: 'Audit trail',
  controls: 'Controls',
};

@Component({
  selector: 'pf-campaign-page',
  imports: [
    RouterLink,
    LucideArrowRight,
    LucideCalendarDays,
    LucideScale,
    LucideTrophy,
    Badge,
    StatusBadge,
    Button,
    Card,
    CardBody,
    Notice,
    Skeleton,
    Tabs,
    PageHeader,
    QueryError,
    LifecycleStepper,
    OverviewTab,
    TeamsTab,
    InvestorsTab,
    RubricTab,
    SettingsTab,
    IntegrityTab,
    AuditTab,
    ControlsTab,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (q.isPending()) {
      <div class="space-y-5">
        <pf-skeleton class="h-9 w-72" />
        <pf-skeleton class="h-24 w-full" />
        <pf-skeleton class="h-64 w-full" />
      </div>
    } @else if (q.isError()) {
      @if (missing()) {
        <pf-notice tone="warning" title="We could not find this campaign">
          It may have been removed, or it belongs to another lecturer.
          <a action pfButton size="sm" variant="secondary" routerLink="/lecturer">Back to campaigns</a>
        </pf-notice>
      } @else {
        <pf-query-error [error]="q.error()" (retry)="q.refetch()" title="We could not load this campaign" />
      }
    } @else if (q.data(); as c) {
      <pf-page-header [title]="c.title">
        <pf-status-badge eyebrow [status]="c.status" />
        @if (c.module_code) {
          <pf-badge eyebrow>{{ c.module_code }}</pf-badge>
        }
        @if (events.live() && c.status !== 'archived') {
          <pf-badge eyebrow tone="success" live title="This page updates as things happen.">Live updates</pf-badge>
        }
        <span description class="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span class="inline-flex items-center gap-1.5">
            <svg lucideCalendarDays class="size-3.5" aria-hidden="true"></svg>
            {{ date(c.opens_at) }} to {{ date(c.closes_at) }}
          </span>
          @if (running() && c.days_left !== null && c.days_left !== undefined) {
            <span class="num font-medium text-fg">{{ daysLeft(c.days_left) }} left</span>
          }
          <span>{{ c.status_description }}</span>
        </span>
        <ng-container actions>
          @if (['draft', 'open', 'funding'].includes(c.status) && advance(); as a) {
            <button pfButton (click)="t.run(a)" [disabled]="!a.allowed" [loading]="t.pending()" [attr.title]="a.allowed ? null : (a.problems ?? []).join(' ')">
              <svg lucideArrowRight></svg>{{ a.label }}
            </button>
          } @else if (c.status === 'locked') {
            <a pfButton [routerLink]="judgingHref(c.id)"><svg lucideScale></svg>Run the AI Judge</a>
          } @else if (c.status === 'review') {
            <a pfButton [routerLink]="judgingHref(c.id)"><svg lucideScale></svg>Review awards</a>
          } @else if (c.status === 'published') {
            <a pfButton variant="secondary" [routerLink]="judgingHref(c.id)"><svg lucideTrophy></svg>View results</a>
          }
        </ng-container>
      </pf-page-header>

      <pf-card class="mb-6">
        <pf-card-body class="space-y-4">
          <pf-lifecycle-stepper [status]="c.status" [timeline]="c.timeline" />
          @if (blocked(); as a) {
            <pf-notice tone="warning" [title]="'Before you can ' + a.label.toLowerCase()">
              <ul class="list-disc space-y-0.5 pl-5">
                @for (p of a.problems ?? []; track p) {
                  <li>{{ p }}</li>
                }
              </ul>
            </pf-notice>
          }
        </pf-card-body>
      </pf-card>

      <pf-tabs [items]="tabItems" [value]="activeTab()" (valueChange)="setTab($event)" />
      <div role="tabpanel" [attr.aria-labelledby]="'tab-' + activeTab()" class="pt-5">
        @switch (activeTab()) {
          @case ('overview') {
            <pf-overview-tab [campaign]="c" />
          }
          @case ('teams') {
            <pf-teams-tab [campaign]="c" />
          }
          @case ('investors') {
            <pf-investors-tab [campaign]="c" />
          }
          @case ('rubric') {
            <pf-rubric-tab [campaign]="c" />
          }
          @case ('settings') {
            <pf-settings-tab [campaign]="c" />
          }
          @case ('integrity') {
            <pf-integrity-tab [campaign]="c" />
          }
          @case ('audit') {
            <pf-audit-tab [campaign]="c" />
          }
          @case ('controls') {
            <pf-controls-tab [campaign]="c" />
          }
        }
      </div>
    }
  `,
})
export class CampaignPage {
  private readonly router = inject(Router);
  /** Route parameter :id and the ?tab= query parameter, bound by the router. */
  readonly id = input.required<string>();
  readonly tab = input<string | undefined>();

  protected readonly date = date;
  protected readonly judgingHref = judgingHref;
  protected readonly tabItems: TabItem[] = CAMPAIGN_TABS.map((t) => ({ value: t, label: TAB_LABELS[t] }));
  protected readonly q = injectCampaign(() => this.id());
  protected readonly events = injectCampaignEvents(this.id);
  protected readonly t = injectTransitionAction(() => this.id());

  protected readonly activeTab = computed<CampaignTab>(() => {
    const requested = this.tab() ?? 'overview';
    return (CAMPAIGN_TABS as readonly string[]).includes(requested) ? (requested as CampaignTab) : 'overview';
  });
  protected readonly missing = computed(() => {
    const e = this.q.error();
    return e instanceof ApiError && (e.status === 404 || e.status === 403);
  });
  protected readonly running = computed(() => ['open', 'funding'].includes(this.q.data()?.status ?? ''));
  protected readonly advance = computed(() => this.q.data()?.manage?.transitions.find((o) => o.kind === 'advance') ?? null);
  /** Says why the next stage is not available yet, in plain words. */
  protected readonly blocked = computed(() => {
    const a = this.advance();
    const status = this.q.data()?.status ?? '';
    return a && !a.allowed && ['draft', 'open', 'funding'].includes(status) ? a : null;
  });

  constructor() {
    injectCrumbs(() => [{ label: 'Campaigns', href: '/lecturer' }, { label: this.q.data()?.title ?? 'Campaign' }]);
  }

  protected daysLeft(days: number): string {
    return pluralize(Math.max(0, days), 'day');
  }

  protected setTab(next: string): void {
    void this.router.navigate([], { queryParams: { tab: next === 'overview' ? null : next }, queryParamsHandling: 'merge', replaceUrl: true });
  }
}
