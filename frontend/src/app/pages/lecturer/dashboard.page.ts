import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LucideArrowRight, LucideCalendarDays, LucideCoins, LucideListChecks, LucidePlus } from '@lucide/angular';
import { AuthService } from '../../core/auth';
import { date, money, num, pct } from '../../core/format';
import { injectCampaigns, injectOverview, type CampaignListItem } from '../../core/queries/campaign';
import { pluralize } from '../../core/utils';
import { QueryError } from '../../features/campaign/common';
import { campaignHref, stepHref } from '../../features/campaign/paths';
import { injectCrumbs } from '../../shell/shell-state';
import { Badge, StatusBadge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardFooter, IconTile } from '../../ui/card';
import { Meter, Stat, StatRow } from '../../ui/data';
import { EmptyState, Skeleton } from '../../ui/feedback';
import { PageHeader, SectionHeader } from '../../ui/page';

const PRIORITY = ['funding', 'open', 'locked', 'review', 'draft', 'published', 'archived'];

function greetingName(fullName: string | undefined): string {
  if (!fullName) return '';
  const parts = fullName.trim().split(/\s+/);
  const isTitle = (p: string) => /^(dr|mr|ms|mrs|prof|assoc|ap)\.?$/i.test(p);
  // Malaysian names: the last part is often the father's name, so greet by title + given name
  // ("Dr. Aisha Rahman" -> "Dr. Aisha"), as the original prototype did.
  if (parts.length > 1 && isTitle(parts[0])) return `${parts[0].replace(/\.?$/, '.')} ${parts[1]}`;
  return parts[0];
}

@Component({
  selector: 'pf-next-step-card',
  imports: [RouterLink, Card, CardBody, IconTile, Button, Skeleton, LucideListChecks, LucideArrowRight],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (overview.isPending()) {
      <pf-skeleton class="h-[84px] w-full" />
    } @else if (overview.data()?.next_step; as step) {
      <pf-card class="border-primary-line/70 bg-[linear-gradient(100deg,var(--primary-soft),var(--card)_60%)]">
        <pf-card-body class="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div class="flex items-start gap-3.5">
            <pf-icon-tile tone="primary"><svg lucideListChecks></svg></pf-icon-tile>
            <div class="min-w-0">
              <div class="text-[12px] font-medium uppercase tracking-[0.04em] text-link">Next step · {{ campaign().title }}</div>
              <div class="mt-0.5 text-[15px] font-semibold">{{ step.title }}</div>
              <p class="mt-0.5 text-[13px] text-fg-muted">{{ step.text }}</p>
            </div>
          </div>
          @if (step.action; as action) {
            <a pfButton class="shrink-0" [routerLink]="link(action.target).path" [queryParams]="link(action.target).query">
              {{ action.label }}<svg lucideArrowRight class="order-last"></svg>
            </a>
          }
        </pf-card-body>
      </pf-card>
    }
  `,
})
export class NextStepCard {
  readonly campaign = input.required<CampaignListItem>();
  protected readonly overview = injectOverview(() => this.campaign().id);
  protected link(target: string): { path: string; query: Record<string, string> | null } {
    const [path, qs] = stepHref(this.campaign().id, target).split('?');
    return { path, query: qs ? Object.fromEntries(new URLSearchParams(qs).entries()) : null };
  }
}

@Component({
  selector: 'pf-campaign-card',
  imports: [RouterLink, Card, CardBody, CardFooter, StatusBadge, Meter, Stat, LucideCalendarDays, LucideCoins, LucideArrowRight],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let c = campaign();
    <pf-card class="relative flex h-full flex-col transition-shadow hover:shadow-2">
      <pf-card-body class="flex-1">
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0">
            <h3 class="text-[15px] font-semibold leading-snug">
              <a [routerLink]="href().path" [queryParams]="href().query" class="after:absolute after:inset-0 hover:underline">{{ c.title }}</a>
            </h3>
            <div class="mt-1 flex items-center gap-1.5 text-[12.5px] text-fg-muted">
              <svg lucideCalendarDays class="size-3.5" aria-hidden="true"></svg>
              {{ date(c.opens_at) }} to {{ date(c.closes_at) }}
            </div>
          </div>
          <pf-status-badge [status]="c.status" />
        </div>
        <p class="mt-3 line-clamp-2 text-[13px] leading-relaxed text-fg-muted">{{ c.description || 'No description yet.' }}</p>

        <div class="mt-4">
          <pf-meter [value]="ready()" [max]="teams() > 1 ? teams() : 1" tone="funding" size="sm" label="Proposals ready">
            <span value>Proposals ready</span>
            <span value class="num">{{ ready() }} of {{ teams() }} ({{ pct(ready(), teams()) }})</span>
          </pf-meter>
        </div>

        <div class="mt-4 flex flex-wrap gap-x-8 gap-y-3">
          <pf-stat size="sm" label="Teams" [value]="num(teams())" />
          <pf-stat size="sm" label="Backed" [value]="money(c.stats?.raised ?? 0)" tone="funding" />
          <pf-stat size="sm" [label]="running() ? 'Days left' : c.status === 'draft' ? 'Closes' : 'Closed'" [value]="lastValue()" />
        </div>
      </pf-card-body>
      <!-- Not "relative": a positioned footer would paint over the card's stretched link (the ::after of the title link), so Manage and the footer could not be clicked. -->
      <pf-card-footer class="justify-between">
        <span class="inline-flex items-center gap-1.5 text-[12.5px] text-fg-subtle">
          <svg lucideCoins class="size-3.5" aria-hidden="true"></svg>
          {{ pluralize(c.stats?.students ?? 0, 'student') }}, {{ pluralize(c.stats?.investors ?? 0, 'investor') }}
        </span>
        <span class="inline-flex items-center gap-1 text-[13px] font-medium text-link">Manage <svg lucideArrowRight class="size-3.5" aria-hidden="true"></svg></span>
      </pf-card-footer>
    </pf-card>
  `,
})
export class CampaignCard {
  readonly campaign = input.required<CampaignListItem>();
  protected readonly date = date;
  protected readonly money = money;
  protected readonly num = num;
  protected readonly pct = pct;
  protected readonly pluralize = pluralize;
  protected readonly href = computed(() => ({ path: campaignHref(this.campaign().id), query: null }));
  protected readonly teams = computed(() => this.campaign().stats?.teams ?? 0);
  protected readonly ready = computed(() => this.campaign().stats?.proposals_ready ?? 0);
  protected readonly running = computed(() => ['open', 'funding'].includes(this.campaign().status));
  protected readonly lastValue = computed(() => {
    const c = this.campaign();
    if (this.running()) return c.days_left !== null && c.days_left !== undefined ? String(Math.max(0, c.days_left)) : '—';
    return date(c.closes_at);
  });
}

@Component({
  selector: 'pf-lecturer-dashboard-page',
  imports: [
    RouterLink,
    LucidePlus,
    Badge,
    StatusBadge,
    Button,
    Card,
    CardBody,
    Stat,
    StatRow,
    EmptyState,
    Skeleton,
    PageHeader,
    SectionHeader,
    QueryError,
    NextStepCard,
    CampaignCard,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-page-header [title]="name() ? 'Good to see you, ' + name() : 'Your campaigns'" [description]="description()">
      @if (focus(); as f) {
        <ng-container ngProjectAs="[eyebrow]">
          <pf-status-badge [status]="f.status" />
          @if (f.module_code) {
            <pf-badge>{{ f.module_code }}</pf-badge>
          }
        </ng-container>
      }
      <a actions pfButton routerLink="/lecturer/campaigns/new"><svg lucidePlus></svg>Create campaign</a>
    </pf-page-header>

    @if (campaigns.isPending()) {
      <div class="space-y-5">
        <pf-skeleton class="h-24 w-full" />
        <pf-skeleton class="h-16 w-full" />
        <div class="grid gap-4 md:grid-cols-2">
          <pf-skeleton class="h-56" />
          <pf-skeleton class="h-56" />
        </div>
      </div>
    } @else if (campaigns.isError()) {
      <pf-query-error [error]="campaigns.error()" (retry)="campaigns.refetch()" title="We could not load your campaigns" />
    } @else if (list().length === 0) {
      <pf-card>
        <pf-empty-state [icon]="listIcon" title="Start your first campaign">
          A campaign holds one pitch assignment: its rubric, teams, investors, funding rules and awards. Setup takes a few minutes.
          <a action pfButton routerLink="/lecturer/campaigns/new"><svg lucidePlus></svg>Create campaign</a>
        </pf-empty-state>
      </pf-card>
    } @else {
      <div class="space-y-6">
        @if (focus(); as f) {
          <pf-next-step-card [campaign]="f" />
        }

        <pf-card>
          <pf-card-body>
            <pf-stat-row>
              <pf-stat label="Campaigns" [value]="num(list().length)" [hint]="totals().running + ' running now'" />
              <pf-stat label="Teams" [value]="num(totals().teams)" [hint]="pluralize(totals().students, 'student')" />
              <pf-stat label="Backed so far" [value]="money(totals().raised)" tone="funding" hint="Across all campaigns" />
              <pf-stat label="Average per team" [value]="money(totals().teams ? totals().raised / totals().teams : 0)" hint="Virtual dollars" />
            </pf-stat-row>
          </pf-card-body>
        </pf-card>

        <section aria-labelledby="my-campaigns">
          <pf-section-header title="My campaigns" description="Only campaigns you own appear here." id="my-campaigns" />
          <div class="grid gap-4 md:grid-cols-2">
            @for (c of list(); track c.id) {
              <pf-campaign-card [campaign]="c" />
            }
          </div>
        </section>
      </div>
    }
  `,
})
export class LecturerDashboardPage {
  private readonly auth = inject(AuthService);
  protected readonly num = num;
  protected readonly pluralize = pluralize;
  protected readonly money = money;
  protected readonly listIcon = LucideListChecks;
  protected readonly campaigns = injectCampaigns();
  protected readonly list = computed(() => this.campaigns.data()?.campaigns ?? []);
  protected readonly name = computed(() => greetingName(this.auth.me.data()?.user.full_name));

  protected readonly focus = computed(() => {
    const open = this.list().filter((c) => c.status !== 'archived');
    return [...open].sort((a, b) => PRIORITY.indexOf(a.status) - PRIORITY.indexOf(b.status))[0] ?? null;
  });

  protected readonly totals = computed(() => {
    const list = this.list();
    return {
      running: list.filter((c) => ['open', 'funding'].includes(c.status)).length,
      teams: list.reduce((n, c) => n + (c.stats?.teams ?? 0), 0),
      students: list.reduce((n, c) => n + (c.stats?.students ?? 0), 0),
      raised: list.reduce((n, c) => n + (c.stats?.raised ?? 0), 0),
    };
  });

  protected readonly description = computed(() => {
    if (!this.campaigns.isSuccess()) return undefined;
    const list = this.list();
    if (list.length === 0) return 'You have no campaigns yet. Create one to start a semester.';
    const focus = this.focus();
    let tail = '';
    if (focus && focus.days_left !== null && focus.days_left !== undefined && ['open', 'funding'].includes(focus.status)) {
      tail = ` ${focus.title} closes in ${pluralize(Math.max(0, focus.days_left), 'day')}.`;
    } else if (focus) {
      tail = ` ${focus.title} is ${focus.status_label.toLowerCase()}.`;
    }
    return `You own ${pluralize(list.length, 'campaign')}.${tail}`;
  });

  constructor() {
    injectCrumbs(() => [{ label: 'Campaigns' }]);
  }
}
