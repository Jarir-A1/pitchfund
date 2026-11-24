import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import {
  LucideArchive,
  LucideAward,
  LucideCoins,
  LucideHourglass,
  LucideMessageSquareWarning,
  LucidePrinter,
  LucideShieldCheck,
  LucideTrophy,
} from '@lucide/angular';
import { errorMessage, isApiError } from '../../core/api';
import { date, money, num, score } from '../../core/format';
import { base, injectResults, type Award, type ParticipantRole, type ResultsOut } from '../../core/queries/participant';
import { cn, pluralize } from '../../core/utils';
import { injectCrumbs } from '../../shell/shell-state';
import { AwardBadge, Badge, StatusBadge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader, IconTile } from '../../ui/card';
import { Stat, StatRow, TABLE } from '../../ui/data';
import { EmptyState, Notice, Skeleton } from '../../ui/feedback';
import { PageHeader } from '../../ui/page';
import { QuoteBlock } from '../../ui/quote';
import { injectParticipantCampaign } from './campaign-layout';

type PodiumEntry = ResultsOut['podium'][number];
const STEP_TONE = { '1st': 'bg-award-soft border-award-line', '2nd': 'bg-silver-soft border-line', '3rd': 'bg-bronze-soft border-line' };

@Component({
  selector: 'pf-podium-step',
  imports: [Badge, AwardBadge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex flex-col justify-end' },
  template: `
    <div class="mb-2 px-1 text-center">
      @if (entry(); as e) {
        <div class="truncate text-[14px] font-semibold">{{ e.display_name }}</div>
        <div class="mt-1 flex flex-wrap items-center justify-center gap-1.5">
          @if (e.is_own_team) {
            <pf-badge tone="primary">Your team</pf-badge>
          }
        </div>
        @if (e.funding_total !== null) {
          <div class="num mt-1 text-[12.5px] text-funding">{{ money(e.funding_total) }} raised</div>
        }
      } @else {
        <div class="text-[13px] text-fg-subtle">Not awarded</div>
      }
    </div>
    <div [class]="blockClass()"><pf-award-badge [award]="place()" /></div>
  `,
})
export class PodiumStep {
  readonly entry = input<PodiumEntry | undefined>();
  readonly place = input.required<'1st' | '2nd' | '3rd'>();
  readonly tall = input.required<string>();
  protected readonly money = money;
  protected readonly blockClass = computed(() =>
    cn('flex items-start justify-center rounded-t-[var(--r-lg)] border border-b-0 pt-3', STEP_TONE[this.place()], this.tall()),
  );
}

@Component({
  selector: 'pf-results-view',
  imports: [
    RouterLink,
    AwardBadge,
    Badge,
    StatusBadge,
    Button,
    Card,
    CardBody,
    CardHeader,
    IconTile,
    Stat,
    StatRow,
    ...TABLE,
    EmptyState,
    Notice,
    Skeleton,
    PageHeader,
    QuoteBlock,
    PodiumStep,
    LucideAward,
    LucideCoins,
    LucidePrinter,
    LucideShieldCheck,
    LucideTrophy,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (query.isLoading()) {
      <div aria-busy="true">
        <pf-skeleton class="mb-6 h-8 w-48" />
        <pf-skeleton class="mb-5 h-64" />
        <pf-skeleton class="h-48" />
      </div>
    } @else if (notPublishedError()) {
      <div class="space-y-5">
        <pf-page-header title="Results" [description]="campaign.data()?.title">
          @if (campaign.data(); as c) {
            <pf-status-badge eyebrow [status]="c.status" />
          }
        </pf-page-header>
        <pf-card>
          @if (campaign.data()?.status === 'archived') {
            <pf-empty-state [icon]="archiveIcon" title="Results were not published">
              This campaign was archived without published results. It is now a read-only record.
            </pf-empty-state>
          } @else {
            <pf-empty-state [icon]="hourglassIcon" title="Results are not published yet">{{ waitingText() }}</pf-empty-state>
          }
        </pf-card>
      </div>
    } @else if (query.data(); as data) {
      <div class="space-y-5">
        <pf-page-header title="Results" [description]="published() ? data.campaign_title + '. Confirmed by ' + (lecturer() ?? 'your lecturer') + '.' : data.campaign_title" class="!mb-1">
          @if (published()) {
            <button actions pfButton variant="secondary" class="no-print" (click)="print()"><svg lucidePrinter></svg>Print</button>
          }
        </pf-page-header>

        @if (!published()) {
          <pf-card>
            <pf-empty-state [icon]="hourglassIcon" title="Results are not published yet">{{ waitingText() }}</pf-empty-state>
          </pf-card>
        } @else {
          <!-- Podium -->
          <pf-card>
            <pf-card-header title="The podium" [description]="data.published_at ? 'Published ' + date(data.published_at) : null">
              <pf-icon-tile icon tone="award"><svg lucideTrophy></svg></pf-icon-tile>
            </pf-card-header>
            <pf-card-body class="space-y-5">
              <div class="mx-auto grid max-w-[640px] grid-cols-3 items-end gap-3" role="list" aria-label="Winners">
                <div role="listitem"><pf-podium-step [entry]="by('2nd')" place="2nd" tall="h-20" /></div>
                <div role="listitem"><pf-podium-step [entry]="by('1st')" place="1st" tall="h-28" /></div>
                <div role="listitem"><pf-podium-step [entry]="by('3rd')" place="3rd" tall="h-14" /></div>
              </div>
              @if (by('funding_prize'); as prize) {
                <div class="flex flex-wrap items-center justify-between gap-3 rounded-[var(--r-lg)] border border-funding-line bg-funding-soft px-4 py-3">
                  <div class="flex items-center gap-3">
                    <svg lucideCoins class="size-5 text-funding" aria-hidden="true"></svg>
                    <div>
                      <div class="text-[12px] font-medium uppercase tracking-[0.04em] text-funding">Funding prize</div>
                      <div class="text-[15px] font-semibold">{{ prize.display_name }}</div>
                    </div>
                  </div>
                  <div class="flex items-center gap-2">
                    @if (prize.is_own_team) {
                      <pf-badge tone="primary">Your team</pf-badge>
                    }
                    @if (prize.funding_total !== null) {
                      <span class="num text-[13.5px] font-medium text-funding">{{ money(prize.funding_total) }} raised</span>
                    }
                  </div>
                </div>
              }
            </pf-card-body>
          </pf-card>

          <!-- Own scorecard (students) -->
          @if (role() === 'student' && data.own_team; as own) {
            <pf-card>
              <pf-card-header [title]="'Your scorecard: ' + own.team_name" description="Every score quotes the rubric line and the passage in your own proposal.">
                <pf-icon-tile icon tone="ai"><svg lucideShieldCheck></svg></pf-icon-tile>
                <pf-award-badge actions [award]="own.award" />
              </pf-card-header>
              <pf-card-body class="space-y-5">
                <pf-stat-row>
                  <pf-stat label="Your rank" [value]="own.rank ? own.rank + ' of ' + (data.ranking?.length ?? 0) : 'Not shown'" tone="award" />
                  @if (own.scorecard; as card) {
                    <pf-stat label="Rubric score" [value]="score(card.rubric_score, 100)" hint="Weighted across all criteria, out of 100" />
                    <pf-stat label="Version marked" [value]="card.submission_version ? 'v' + card.submission_version : '—'" />
                  }
                </pf-stat-row>
                @if (!own.rank) {
                  <p class="text-[13px] text-fg-muted">{{ lecturer() ?? 'Your lecturer' }} chose not to show ranks to participants.</p>
                }
                @if (own.scorecard && own.scorecard.criteria.length > 0) {
                  <ul class="space-y-2.5">
                    @for (c of own.scorecard.criteria; track c.criterion_id) {
                      <li>
                        <details class="group rounded-[var(--r-lg)] border border-line bg-surface">
                          <summary class="flex cursor-pointer list-none items-center gap-3 px-3.5 py-3 [&::-webkit-details-marker]:hidden">
                            <span class="min-w-0 flex-1">
                              <span class="block text-[14px] font-medium">{{ c.title }}</span>
                              <span class="mt-0.5 flex flex-wrap gap-1.5">
                                @if (c.status === 'escalated') {
                                  <pf-badge tone="neutral">Marked by your lecturer</pf-badge>
                                } @else if (c.overridden) {
                                  <pf-badge tone="warning">Adjusted by your lecturer</pf-badge>
                                }
                                @if (c.status === 'not_scored') {
                                  <pf-badge tone="neutral">Not scored</pf-badge>
                                }
                              </span>
                            </span>
                            <span class="num text-[15px] font-semibold">{{ score(c.effective_score, c.max_score) }}</span>
                            <span class="text-[12px] text-fg-subtle group-open:hidden">Show</span>
                            <span class="hidden text-[12px] text-fg-subtle group-open:inline">Hide</span>
                          </summary>
                          <div class="space-y-2 border-t border-line px-3.5 py-3">
                            @if (c.rubric_quote) {
                              <pf-quote source="The rubric says" tone="rubric">{{ c.rubric_quote }}</pf-quote>
                            }
                            @if (c.proposal_quote) {
                              <pf-quote source="Your proposal says" tone="proposal">{{ c.proposal_quote }}</pf-quote>
                            } @else {
                              <p class="text-[13px] text-fg-muted">
                                {{
                                  c.status === 'escalated'
                                    ? 'No passage in your proposal could be matched to this line, so your lecturer marked it by hand.'
                                    : 'There is no quotation for this criterion.'
                                }}
                              </p>
                            }
                          </div>
                        </details>
                      </li>
                    }
                  </ul>
                } @else {
                  <p class="text-[13.5px] text-fg-muted">A detailed scorecard is not available for your team.</p>
                }
              </pf-card-body>
            </pf-card>
          }

          <!-- Backed teams (investors) -->
          @if (role() === 'investor') {
            <pf-card>
              <pf-card-header title="Teams you backed" description="How the teams you chose finished. Scores are never shown to investors.">
                <pf-icon-tile icon tone="funding"><svg lucideCoins></svg></pf-icon-tile>
              </pf-card-header>
              @if (data.backed_teams.length === 0) {
                <pf-empty-state compact title="You did not back any team">You can only see how teams finished when you have invested in them.</pf-empty-state>
              } @else {
                <pf-card-body class="border-b border-line">
                  <pf-stat-row>
                    <pf-stat label="Teams backed" [value]="num(data.backed_teams.length)" />
                    <pf-stat label="Placed on the podium" [value]="num(hits())" tone="award" />
                    <pf-stat label="Hit rate" [value]="hitRate()" hint="Backed teams that won an award" />
                    <pf-stat label="Total invested" [value]="money(invested())" />
                  </pf-stat-row>
                </pf-card-body>
                <div pfTableWrap>
                  <table pfTable>
                    <thead>
                      <tr>
                        <th pfTh>Team</th>
                        <th pfTh numeric>You put in</th>
                        <th pfTh>Result</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (b of data.backed_teams; track $index) {
                        <tr pfTr>
                          <td pfTd class="font-medium">
                            @if (b.team_id) {
                              <a [routerLink]="root() + '/teams/' + b.team_id" class="hover:underline">{{ b.display_name }}</a>
                            } @else {
                              {{ b.display_name }}
                            }
                          </td>
                          <td pfTd numeric>{{ money(b.my_investment) }}</td>
                          <td pfTd>
                            @if (b.award) {
                              <pf-award-badge [award]="b.award" />
                            } @else {
                              <span class="text-[13px] text-fg-muted">No award</span>
                            }
                          </td>
                        </tr>
                      }
                    </tbody>
                  </table>
                </div>
              }
            </pf-card>
          }

          <!-- Ranking -->
          @if (data.ranking && data.ranking.length > 0) {
            <pf-card>
              <pf-card-header title="Ranking" description="Order only. Other teams' scores are private.">
                <pf-icon-tile icon><svg lucideAward></svg></pf-icon-tile>
              </pf-card-header>
              <div pfTableWrap>
                <table pfTable>
                  <thead>
                    <tr>
                      <th pfTh numeric class="w-16">Rank</th>
                      <th pfTh>Team</th>
                      <th pfTh>Award</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (r of data.ranking; track r.team_id) {
                      <tr pfTr [selected]="r.is_own_team">
                        <td pfTd numeric class="font-medium">{{ r.rank }}</td>
                        <td pfTd class="font-medium">
                          {{ r.display_name }}
                          @if (r.is_own_team) {
                            <span class="ml-2 align-middle"><pf-badge tone="primary">Your team</pf-badge></span>
                          }
                        </td>
                        <td pfTd>
                          @if (r.award) {
                            <pf-award-badge [award]="r.award" />
                          } @else {
                            <span class="text-fg-subtle">—</span>
                          }
                        </td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            </pf-card>
          }

          @if (role() === 'investor' && data.funding && data.funding.length > 0) {
            <pf-card>
              <pf-card-header title="Funding by team" [description]="data.funding_note" />
              <div pfTableWrap>
                <table pfTable>
                  <thead>
                    <tr>
                      <th pfTh>Team</th>
                      <th pfTh numeric>Raised</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (f of data.funding; track f.team_id) {
                      <tr pfTr>
                        <td pfTd class="font-medium">{{ f.display_name }}</td>
                        <td pfTd numeric>{{ f.total === null ? 'Hidden' : money(f.total) }}</td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            </pf-card>
          }

          @if (data.funding_note && role() === 'student') {
            <p class="text-[12.5px] text-fg-subtle">{{ data.funding_note }}</p>
          }

          @if (role() === 'student') {
            <pf-notice tone="neutral" [icon]="disagreeIcon" title="Disagree with a score?" class="no-print">
              Talk to {{ lecturer() ?? 'your lecturer' }}. They can read the evidence for any criterion and change a score. Every change is written to the
              audit log. {{ data.published_at ? 'Results were published on ' + date(data.published_at) + '.' : '' }}
            </pf-notice>
          }
          <p class="hidden text-[12px] text-fg-subtle print:block">{{ awardsLine() }} announced. Virtual dollars only; no real money was used.</p>
        }
      </div>
    } @else {
      <pf-page-header title="Results" />
      <pf-notice tone="danger" title="We could not load the results">
        {{ errorMessage(query.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="query.refetch()">Try again</button>
      </pf-notice>
    }
  `,
})
export class ResultsView {
  readonly cid = input.required<string>();
  readonly role = input.required<ParticipantRole>();
  protected readonly money = money;
  protected readonly num = num;
  protected readonly date = date;
  protected readonly score = score;
  protected readonly errorMessage = errorMessage;
  protected readonly archiveIcon = LucideArchive;
  protected readonly hourglassIcon = LucideHourglass;
  protected readonly disagreeIcon = LucideMessageSquareWarning;
  protected readonly campaign = injectParticipantCampaign(this.cid);
  protected readonly query = injectResults(this.cid);
  protected readonly root = computed(() => base(this.role(), this.cid()));
  protected readonly lecturer = computed(() => this.campaign.data()?.lecturer_name);
  protected readonly notPublishedError = computed(() => isApiError(this.query.error(), 'RESULTS_NOT_PUBLISHED'));
  protected readonly published = computed(() => {
    const d = this.query.data();
    return !!d && (d.status === 'published' || d.status === 'archived' || !!d.published_at);
  });
  protected readonly waitingText = computed(
    () =>
      `The AI Judge only proposes scores. ${this.lecturer() ?? 'The lecturer'} reads the evidence for each score and confirms the awards personally. Nothing is final until then. This page updates by itself when the results go live.`,
  );
  protected readonly hits = computed(() => (this.query.data()?.backed_teams ?? []).filter((b) => b.award !== null).length);
  protected readonly invested = computed(() => (this.query.data()?.backed_teams ?? []).reduce((s, b) => s + b.my_investment, 0));
  protected readonly hitRate = computed(() => {
    const n = this.query.data()?.backed_teams.length ?? 0;
    return n ? `${Math.round((this.hits() / n) * 100)}%` : '0%';
  });
  protected readonly awardsLine = computed(() => pluralize(this.query.data()?.podium.length ?? 0, 'award'));

  constructor() {
    injectCrumbs(() => [{ label: this.campaign.data()?.title ?? 'Campaign' }, { label: 'Results' }]);
  }

  protected by(award: Award): PodiumEntry | undefined {
    return this.query.data()?.podium.find((p) => p.award === award);
  }

  protected print(): void {
    window.print();
  }
}
