import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LucideArrowRight, LucideHistory, LucideScale, LucideUndo2, LucideWallet } from '@lucide/angular';
import { errorMessage } from '../../core/api';
import { dateTime, money, pct } from '../../core/format';
import { base, injectWallet, type ParticipantRole } from '../../core/queries/participant';
import { pluralize } from '../../core/utils';
import { injectCrumbs } from '../../shell/shell-state';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader, IconTile } from '../../ui/card';
import { Meter, Stat, StatRow, TABLE } from '../../ui/data';
import { EmptyState, Notice, Skeleton } from '../../ui/feedback';
import { TeamMark } from '../../ui/identity';
import { PageHeader } from '../../ui/page';
import { injectParticipantCampaign } from './campaign-layout';
import { injectWithdraw } from './invest';

@Component({
  selector: 'pf-wallet-view',
  imports: [
    RouterLink,
    Badge,
    Button,
    Card,
    CardBody,
    CardHeader,
    IconTile,
    Meter,
    Stat,
    StatRow,
    ...TABLE,
    EmptyState,
    Notice,
    Skeleton,
    TeamMark,
    PageHeader,
    LucideArrowRight,
    LucideHistory,
    LucideUndo2,
    LucideWallet,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (query.isLoading()) {
      <div aria-busy="true">
        <pf-skeleton class="mb-6 h-8 w-56" />
        <pf-skeleton class="mb-5 h-28" />
        <pf-skeleton class="mb-5 h-32" />
        <pf-skeleton class="h-64" />
      </div>
    } @else if (query.data(); as w) {
      <div class="space-y-5">
        <pf-page-header
          [title]="title()"
          [description]="
            investor()
              ? 'Where your virtual dollars are placed, and how close each position is to the cap.'
              : 'Your virtual dollars, the teams you have backed, and everything you have done.'
          "
          class="!mb-1"
        >
          <a actions pfButton [routerLink]="root() + '/browse'"><svg lucideArrowRight></svg>Browse teams</a>
        </pf-page-header>

        @if (w.revoked) {
          <pf-notice tone="danger" title="Your wallet was withdrawn by the lecturer">You cannot invest any more. Ask your lecturer if you think this is a mistake.</pf-notice>
        }
        @if (!w.can_invest && !w.revoked && w.invest_note) {
          <pf-notice tone="info" title="Investing is closed for now">{{ w.invest_note }}</pf-notice>
        }

        <pf-card>
          <pf-card-body>
            <pf-stat-row>
              <pf-stat [label]="investor() ? 'Allocated' : 'Opening balance'" [value]="money(w.opening)" />
              <pf-stat label="Invested" [value]="money(w.invested)" [hint]="w.opening ? pct(w.invested, w.opening) + ' of the total' : null" />
              <pf-stat [label]="investor() ? 'Remaining' : 'In your wallet'" [value]="money(w.balance)" tone="funding" [flashKey]="w.balance" />
              <pf-stat label="Teams at cap" [value]="w.teams_at_cap" [hint]="'Cap ' + money(w.cap) + ' per team'" />
            </pf-stat-row>
          </pf-card-body>
        </pf-card>

        <pf-card>
          <pf-card-header title="Your wallet counts once you back enough teams" description="Spreading your money across several teams keeps the funding signal fair.">
            @if (w.complete) {
              <pf-badge actions tone="success">Complete</pf-badge>
            } @else {
              <pf-badge actions tone="warning">Not yet</pf-badge>
            }
          </pf-card-header>
          <pf-card-body class="space-y-2">
            <pf-meter [value]="w.distinct_teams" [max]="w.min_required > 1 ? w.min_required : 1" [tone]="w.complete ? 'funding' : 'primary'" label="Teams backed so far" />
            <p class="text-[13.5px] text-fg-muted">
              @if (w.complete) {
                You have backed {{ teams(w.distinct_teams) }}. That meets the minimum of {{ w.min_required }}.
              } @else {
                You have backed <span class="num font-medium text-fg">{{ w.distinct_teams }}</span> of the
                <span class="num font-medium text-fg">{{ w.min_required }}</span> teams you need. Back
                <span class="num font-medium text-fg">{{ w.remaining_to_complete }}</span> more to complete your wallet.
              }
            </p>
          </pf-card-body>
        </pf-card>

        @if (investor() && concentrated()) {
          <pf-notice tone="warning" title="Your money is concentrated">{{ concentrationText() }}</pf-notice>
        }
        @if (investor() && !concentrated() && w.holdings.length > 0 && largest(); as l) {
          <pf-notice tone="success" title="Your positions are spread out">Your largest position is {{ pct(l.amount, w.invested) }} of what you have invested.</pf-notice>
        }

        <pf-card>
          <pf-card-header [title]="investor() ? 'Holdings' : 'Where your money went'" [description]="'Each bar is your position against the ' + money(w.cap) + ' cap for one team.'">
            <pf-icon-tile icon tone="funding"><svg lucideWallet></svg></pf-icon-tile>
          </pf-card-header>
          @if (w.holdings.length === 0) {
            <pf-empty-state [icon]="walletIcon" title="You have not backed a team yet">
              Read a few pitches, then put some of your virtual dollars into the ones you believe in.
              <a action pfButton [routerLink]="root() + '/browse'">Browse teams</a>
            </pf-empty-state>
          } @else {
            <ul class="divide-y divide-line">
              @for (h of w.holdings; track h.team_id) {
                <li class="grid gap-3 px-4 py-3.5 sm:grid-cols-[minmax(0,1fr)_minmax(180px,260px)] sm:items-center sm:px-5">
                  <div class="flex min-w-0 items-center gap-3">
                    <pf-team-mark [name]="h.display_name" [code]="h.code" [colorIndex]="h.color_index" [anonymised]="!!campaign.data()?.anonymised_display" />
                    <div class="min-w-0">
                      @if (h.listed) {
                        <a [routerLink]="root() + '/teams/' + h.team_id" class="block truncate text-[14px] font-medium hover:underline">{{ h.display_name }}</a>
                      } @else {
                        <span class="block truncate text-[14px] font-medium">{{ h.display_name }}</span>
                      }
                      <p class="truncate text-[12.5px] text-fg-muted">{{ h.listed ? h.idea : 'No longer listed' }}</p>
                    </div>
                  </div>
                  <div>
                    <pf-meter [value]="h.amount" [max]="w.cap > 1 ? w.cap : 1" [tone]="h.at_cap ? 'warning' : 'funding'" size="sm" [label]="'Your position in ' + h.display_name" />
                    <div class="mt-1.5 flex items-center justify-between text-[12.5px]">
                      <span class="num font-medium">{{ money(h.amount) }}</span>
                      <span class="text-fg-muted">{{ h.at_cap ? 'At cap' : money(h.cap_left) + ' room left' }}</span>
                    </div>
                  </div>
                </li>
              }
            </ul>
          }
        </pf-card>

        <pf-card>
          <pf-card-header title="History" description="Newest first. Click a team to open its pitch.">
            <pf-icon-tile icon><svg lucideHistory></svg></pf-icon-tile>
          </pf-card-header>
          @if (w.entries.length === 0) {
            <pf-empty-state compact title="Nothing here yet">Your investments and withdrawals will be listed here.</pf-empty-state>
          } @else {
            <div pfTableWrap>
              <table pfTable>
                <thead>
                  <tr>
                    <th pfTh>When</th>
                    <th pfTh>Team</th>
                    <th pfTh>What happened</th>
                    <th pfTh numeric>Amount</th>
                    <th pfTh><span class="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  @for (e of w.entries; track e.id) {
                    @let reversal = e.entry_type === 'REVERSAL';
                    <tr pfTr>
                      <td pfTd class="whitespace-nowrap text-fg-muted">{{ dateTime(e.created_at) }}</td>
                      <td pfTd>
                        @if (e.listed) {
                          <a [routerLink]="root() + '/teams/' + e.team_id" class="font-medium hover:underline">{{ e.display_name }}</a>
                        } @else {
                          <span class="font-medium">{{ e.display_name }}</span>
                        }
                      </td>
                      <td pfTd>
                        @if (reversal) {
                          <pf-badge>{{ e.note ? 'Refunded' : 'Withdrawn' }}</pf-badge>
                        } @else if (e.reversed) {
                          <pf-badge tone="neutral">Invested, then withdrawn</pf-badge>
                        } @else {
                          <pf-badge tone="funding">Invested</pf-badge>
                        }
                        @if (e.note) {
                          <span class="ml-2 text-[12.5px] text-fg-muted">{{ e.note }}</span>
                        }
                      </td>
                      <td pfTd numeric [class]="reversal ? 'text-fg-muted' : 'text-funding'">{{ reversal ? '+' + money(abs(e.amount)) : '-' + money(abs(e.amount)) }}</td>
                      <td pfTd class="text-right">
                        @if (e.can_withdraw) {
                          <button
                            pfButton
                            size="sm"
                            variant="secondary"
                            [loading]="wd.pending() && wd.pendingId() === e.id"
                            [disabled]="wd.pending()"
                            (click)="wd.withdraw({ id: e.id, display_name: e.display_name, amount: e.amount })"
                          >
                            <svg lucideUndo2></svg>Withdraw
                          </button>
                        }
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          }
        </pf-card>

        @if (investor()) {
          <pf-notice tone="info" [icon]="scaleIcon" title="Why the cap exists">
            No one can put more than {{ money(w.cap) }} into a single team. The cap stops one backer from deciding the result alone, and it keeps the funding
            signal a fair measure of what many people believe.
          </pf-notice>
        }
      </div>
    } @else {
      <pf-page-header [title]="title()" />
      <pf-notice tone="danger" [title]="'We could not load your ' + (investor() ? 'portfolio' : 'wallet')">
        {{ errorMessage(query.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="query.refetch()">Try again</button>
      </pf-notice>
    }
  `,
})
export class WalletView {
  readonly cid = input.required<string>();
  readonly role = input.required<ParticipantRole>();
  protected readonly money = money;
  protected readonly pct = pct;
  protected readonly dateTime = dateTime;
  protected readonly errorMessage = errorMessage;
  protected readonly abs = Math.abs;
  protected readonly walletIcon = LucideWallet;
  protected readonly scaleIcon = LucideScale;
  protected readonly campaign = injectParticipantCampaign(this.cid);
  protected readonly query = injectWallet(this.cid);
  protected readonly wd = injectWithdraw(this.cid);
  protected readonly root = computed(() => base(this.role(), this.cid()));
  protected readonly investor = computed(() => this.role() === 'investor');
  protected readonly title = computed(() => (this.investor() ? 'My portfolio' : 'My wallet'));

  protected readonly largest = computed(() => [...(this.query.data()?.holdings ?? [])].sort((a, b) => b.amount - a.amount)[0] ?? null);
  private readonly largestShare = computed(() => {
    const l = this.largest();
    const w = this.query.data();
    return l && w && w.invested > 0 ? l.amount / w.invested : 0;
  });
  protected readonly concentrated = computed(() => {
    const w = this.query.data();
    return !!w && w.holdings.length > 0 && w.invested > 0 && (this.largestShare() > 0.5 || w.holdings.length < w.min_required);
  });
  protected readonly concentrationText = computed(() => {
    const w = this.query.data();
    const l = this.largest();
    if (!w) return '';
    const first =
      l && this.largestShare() > 0.5
        ? `${pct(l.amount, w.invested)} of what you have invested is in ${l.display_name}. `
        : `You are backing ${pluralize(w.holdings.length, 'team')}. `;
    const second =
      w.holdings.length < w.min_required
        ? `Spreading across at least ${w.min_required} teams makes your wallet count and lowers your risk.`
        : 'Your wallet already counts. Backing more teams would spread your risk further.';
    return first + second;
  });

  constructor() {
    injectCrumbs(() => [{ label: this.campaign.data()?.title ?? 'Campaign' }, { label: this.title() }]);
  }

  protected teams(n: number): string {
    return pluralize(n, 'team');
  }
}
