import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LucideArrowRight, LucideCircle, LucideCircleCheck, LucideListChecks, LucideWallet } from '@lucide/angular';
import { money, num } from '../../core/format';
import { pluralize } from '../../core/utils';
import { injectOverview, type CampaignDetail } from '../../core/queries/campaign';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader, IconTile } from '../../ui/card';
import { Meter, Stat, StatRow } from '../../ui/data';
import { EmptyState } from '../../ui/feedback';
import { TeamMark } from '../../ui/identity';
import { Split } from '../../ui/page';
import { PanelSkeleton, QueryError } from './common';
import { splitHref, stepHref } from './paths';

@Component({
  selector: 'pf-overview-tab',
  imports: [
    RouterLink,
    LucideArrowRight,
    LucideCircle,
    LucideCircleCheck,
    LucideListChecks,
    LucideWallet,
    Button,
    Card,
    CardBody,
    CardHeader,
    IconTile,
    Meter,
    Stat,
    StatRow,
    EmptyState,
    TeamMark,
    Split,
    PanelSkeleton,
    QueryError,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (q.isPending()) {
      <pf-panel-skeleton [rows]="5" />
    } @else if (q.isError()) {
      <pf-query-error [error]="q.error()" (retry)="q.refetch()" />
    } @else if (q.data(); as o) {
      <div class="space-y-5">
        @if (o.next_step; as step) {
          <pf-card class="border-primary-line/70 bg-[linear-gradient(100deg,var(--primary-soft),var(--card)_60%)]">
            <pf-card-body class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div class="flex items-start gap-3.5">
                <pf-icon-tile tone="primary"><svg lucideListChecks></svg></pf-icon-tile>
                <div>
                  <div class="text-[12px] font-medium uppercase tracking-[0.04em] text-link">Next step</div>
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

        <pf-card>
          <pf-card-body>
            <pf-stat-row>
              <pf-stat label="Teams" [value]="num(o.stats.teams)" [hint]="pluralize(o.stats.students, 'student')" />
              <pf-stat label="Investors" [value]="num(o.stats.investors)" />
              <pf-stat label="Backed" [amount]="o.stats.raised" tone="funding" [hint]="pluralize(o.stats.investments, 'investment')" [flashKey]="o.stats.raised" />
              <pf-stat label="Proposals ready" [value]="o.stats.proposals_ready + '/' + o.stats.teams" [hint]="o.stats.submissions + ' with a submission'" />
              <pf-stat label="Unspent" [value]="money(o.stats.unspent)" [hint]="'Students. Investors ' + money(o.stats.investor_unspent)" />
            </pf-stat-row>
          </pf-card-body>
        </pf-card>

        <pf-split>
          <pf-card main>
            <pf-card-header title="Funding by team" description="Listed by team name, not by rank. The ranking appears only when you publish results." />
            @if (o.funding_by_team.length === 0) {
              <pf-empty-state compact title="No teams yet">Form your first team on the Teams tab.</pf-empty-state>
            } @else {
              <ul class="divide-y divide-line">
                @for (t of o.funding_by_team; track t.team_id) {
                  <li class="flex items-center gap-3 px-4 py-3 sm:px-5">
                    <pf-team-mark [name]="t.name" [code]="t.code" [colorIndex]="t.color_index" size="sm" />
                    <div class="min-w-0 flex-1">
                      <div class="flex items-baseline justify-between gap-3">
                        <span class="truncate text-[13.5px] font-medium">{{ t.name }} <span class="font-normal text-fg-subtle">{{ t.code }}</span></span>
                        <span class="num shrink-0 text-[13.5px] font-semibold text-funding">{{ money(t.total) }}</span>
                      </div>
                      <pf-meter [value]="t.total" [max]="maxFunding()" tone="funding" size="sm" [label]="t.name + ' funding'" class="mt-1.5" />
                      <div class="mt-1 text-[12px] text-fg-subtle">
                        {{ t.backers }} {{ t.backers === 1 ? 'backer' : 'backers' }}, {{ t.investments }} {{ t.investments === 1 ? 'investment' : 'investments' }}{{
                          t.low_visibility ? ', low visibility' : ''
                        }}
                      </div>
                    </div>
                  </li>
                }
              </ul>
            }
          </pf-card>

          <ng-container aside>
            <pf-card>
              <pf-card-header title="Setup checklist" [description]="o.checklist_done + ' of ' + o.checklist_total + ' done'">
                <span actions class="num text-[13px] text-fg-muted">{{ checklistPercent() }}%</span>
              </pf-card-header>
              <pf-card-body class="pb-1">
                <pf-meter [value]="o.checklist_done" [max]="o.checklist_total" tone="primary" size="sm" label="Setup progress" />
              </pf-card-body>
              <ul class="divide-y divide-line">
                @for (item of o.checklist; track item.key) {
                  <li class="flex items-start gap-3 px-4 py-3 sm:px-5">
                    @if (item.done) {
                      <svg lucideCircleCheck class="mt-0.5 size-4 shrink-0 text-success" aria-label="Done"></svg>
                    } @else {
                      <svg lucideCircle class="mt-0.5 size-4 shrink-0 text-fg-subtle" aria-label="Not done"></svg>
                    }
                    <div class="min-w-0 flex-1">
                      <div [class]="item.done ? 'text-[13.5px] font-medium text-fg-muted' : 'text-[13.5px] font-medium'">{{ item.title }}</div>
                      <div class="text-[12.5px] text-fg-subtle">{{ item.hint }}</div>
                    </div>
                    @if (!item.done && item.action; as action) {
                      <a pfButton size="sm" variant="secondary" [routerLink]="link(action.target).path" [queryParams]="link(action.target).query">{{ action.label }}</a>
                    }
                  </li>
                }
              </ul>
            </pf-card>

            <pf-card>
              <pf-card-header title="Wallet completion" [description]="'A wallet is complete after backing ' + o.wallet_completion.min_required + (o.wallet_completion.min_required === 1 ? ' team.' : ' different teams.')">
                <svg icon lucideWallet class="size-4 text-fg-subtle" aria-hidden="true"></svg>
              </pf-card-header>
              <pf-card-body class="space-y-4">
                @let wc = o.wallet_completion;
                <div>
                  <div class="mb-1.5 flex justify-between text-[13px]">
                    <span>All wallets</span>
                    <span class="num text-fg-muted">{{ wc.complete }} of {{ wc.total }} ({{ round(wc.percent) }}%)</span>
                  </div>
                  <pf-meter [value]="wc.complete" [max]="wc.total > 1 ? wc.total : 1" tone="funding" label="Wallets complete" />
                </div>
                <div class="grid grid-cols-2 gap-4 text-[13px]">
                  <div>
                    <div class="text-fg-subtle">Students</div>
                    <div class="num font-medium">{{ wc.students.complete }} of {{ wc.students.total }}</div>
                  </div>
                  <div>
                    <div class="text-fg-subtle">Investors</div>
                    <div class="num font-medium">{{ wc.investors.complete }} of {{ wc.investors.total }}</div>
                  </div>
                </div>
              </pf-card-body>
            </pf-card>
          </ng-container>
        </pf-split>
      </div>
    }
  `,
})
export class OverviewTab {
  readonly campaign = input.required<CampaignDetail>();
  protected readonly money = money;
  protected readonly num = num;
  protected readonly pluralize = pluralize;
  protected readonly round = Math.round;
  protected readonly q = injectOverview(() => this.campaign().id);
  protected readonly maxFunding = computed(() => Math.max(1, ...(this.q.data()?.funding_by_team ?? []).map((t) => t.total)));
  protected readonly checklistPercent = computed(() => {
    const o = this.q.data();
    return o ? Math.round((o.checklist_done / Math.max(1, o.checklist_total)) * 100) : 0;
  });

  protected link(target: string): ReturnType<typeof splitHref> {
    return splitHref(stepHref(this.campaign().id, target));
  }
}
