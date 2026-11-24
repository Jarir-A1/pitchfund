import { ChangeDetectionStrategy, Component, computed, inject, input, model, signal } from '@angular/core';
import { DomSanitizer, type SafeResourceUrl } from '@angular/platform-browser';
import { RouterLink } from '@angular/router';
import {
  LucideArrowLeft,
  LucideBookOpen,
  LucideCoins,
  LucideExternalLink,
  LucideFileText,
  LucidePresentation,
  LucideTrendingUp,
  LucideUndo2,
  LucideVideo,
} from '@lucide/angular';
import { errorMessage } from '../../core/api';
import { money, num, relative } from '../../core/format';
import { base, injectPitch, injectProposal, injectWallet, type ParticipantRole, type PitchPageData } from '../../core/queries/participant';
import { pluralize } from '../../core/utils';
import { injectCrumbs } from '../../shell/shell-state';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader, IconTile } from '../../ui/card';
import { CapMeter, KV, Stat } from '../../ui/data';
import { Drawer } from '../../ui/dialog';
import { Notice, Skeleton } from '../../ui/feedback';
import { TeamMark } from '../../ui/identity';
import { PageHeader, Split } from '../../ui/page';
import { injectParticipantCampaign } from './campaign-layout';
import { InvestDialog, injectWithdraw } from './invest';

/** Video players the backend may embed. Anything else opens as a normal link instead. */
const EMBED_HOSTS = ['www.youtube-nocookie.com', 'www.youtube.com', 'youtube.com', 'player.vimeo.com', 'drive.google.com'];

@Component({
  selector: 'pf-proposal-drawer',
  imports: [Drawer, Notice, Skeleton, LucideFileText],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-drawer [(open)]="open" title="Full proposal" [description]="description()">
      <svg icon lucideFileText class="size-4 text-fg-muted"></svg>
      @if (proposal.isLoading()) {
        <div class="space-y-2" aria-busy="true">
          @for (i of [1, 2, 3, 4, 5, 6, 7, 8]; track i) {
            <pf-skeleton class="h-4 w-full" />
          }
        </div>
      }
      @if (proposal.isError()) {
        <pf-notice tone="danger" title="We could not open the proposal">{{ errorMessage(proposal.error()) }}</pf-notice>
      }
      @if (proposal.data(); as p) {
        <p class="mb-3 text-[12.5px] text-fg-subtle">This is the text the AI Judge reads. Layout and images are left out.</p>
        <div class="whitespace-pre-wrap text-[13.5px] leading-relaxed text-fg">{{ p.text }}</div>
      }
    </pf-drawer>
  `,
})
export class ProposalDrawer {
  readonly tid = input.required<string>();
  readonly open = model(false);
  protected readonly errorMessage = errorMessage;
  protected readonly proposal = injectProposal(this.tid, this.open);
  protected readonly description = computed(() => {
    const p = this.proposal.data();
    return p ? `${p.display_name}, version ${p.version_no}, ${num(p.word_count)} words` : null;
  });
}

@Component({
  selector: 'pf-position-card',
  imports: [Card, CardBody, CardHeader, IconTile, Stat, CapMeter, Button, LucideCoins, LucideUndo2],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let position = pitch().position!;
    <pf-card>
      <pf-card-header title="Your position"><pf-icon-tile icon tone="funding"><svg lucideCoins></svg></pf-icon-tile></pf-card-header>
      <pf-card-body class="space-y-4">
        <div class="grid grid-cols-2 gap-4">
          <pf-stat size="sm" label="You put in" [value]="money(position.invested)" [tone]="position.invested > 0 ? 'funding' : 'default'" />
          <pf-stat size="sm" label="Wallet left" [value]="money(position.wallet_left)" />
        </div>
        <div>
          <div class="mb-1.5 flex justify-between text-[12px] text-fg-muted">
            <span>Your share of the cap</span>
            <span class="num">{{ money(position.invested) }} of {{ money(position.cap) }}</span>
          </div>
          <pf-cap-meter [current]="position.invested" [cap]="position.cap" />
        </div>
        @if (entries().length > 0) {
          <div>
            <h3 class="mb-1.5 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Withdraw an investment</h3>
            <ul class="divide-y divide-line rounded-[var(--r)] border border-line">
              @for (e of entries(); track e.id) {
                <li class="flex items-center justify-between gap-3 px-3 py-2 text-[13px]">
                  <span><span class="num font-medium">{{ money(e.amount) }}</span><span class="ml-2 text-fg-subtle">{{ relative(e.created_at) }}</span></span>
                  <button
                    pfButton
                    size="sm"
                    variant="secondary"
                    [loading]="w.pending() && w.pendingId() === e.id"
                    [disabled]="w.pending()"
                    (click)="w.withdraw({ id: e.id, display_name: pitch().display_name, amount: e.amount })"
                  >
                    <svg lucideUndo2></svg>Withdraw
                  </button>
                </li>
              }
            </ul>
          </div>
        }
      </pf-card-body>
    </pf-card>
  `,
})
export class PositionCard {
  readonly cid = input.required<string>();
  readonly pitch = input.required<PitchPageData>();
  protected readonly money = money;
  protected readonly relative = relative;
  protected readonly w = injectWithdraw(this.cid);
  private readonly wallet = injectWallet(this.cid);
  protected readonly entries = computed(() =>
    (this.wallet.data()?.entries ?? []).filter(
      (e) => e.team_id === this.pitch().team_id && e.entry_type === 'INVEST' && e.can_withdraw && !e.reversed,
    ),
  );
}

@Component({
  selector: 'pf-pitch-page',
  imports: [
    RouterLink,
    Badge,
    Button,
    Card,
    CardBody,
    CardHeader,
    IconTile,
    ...KV,
    Stat,
    Notice,
    Skeleton,
    TeamMark,
    PageHeader,
    Split,
    ProposalDrawer,
    PositionCard,
    InvestDialog,
    LucideArrowLeft,
    LucideBookOpen,
    LucideCoins,
    LucideExternalLink,
    LucidePresentation,
    LucideTrendingUp,
    LucideVideo,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (query.isLoading()) {
      <div aria-busy="true">
        <pf-skeleton class="mb-2 h-7 w-72" />
        <pf-skeleton class="mb-6 h-4 w-96 max-w-full" />
        <div class="grid gap-5 lg:grid-cols-[1fr_340px]">
          <pf-skeleton class="h-72" />
          <pf-skeleton class="h-72" />
        </div>
      </div>
    } @else if (query.data(); as p) {
      <div class="mb-4">
        <a pfButton variant="ghost" size="sm" class="-ml-2.5" [routerLink]="root() + '/browse'"><svg lucideArrowLeft></svg>All teams</a>
      </div>
      <pf-page-header [description]="p.idea">
        <pf-badge eyebrow [tone]="status() === 'funding' ? 'funding' : 'neutral'" [live]="status() === 'funding'">
          {{ status() === 'funding' ? 'Funding open' : (campaign.data()?.status_label ?? status()) }}
        </pf-badge>
        @if (p.is_mine) {
          <pf-badge eyebrow tone="primary">Your team</pf-badge>
        }
        <span titleExtra class="flex items-center gap-3">
          <pf-team-mark [name]="p.display_name" [code]="p.code" [colorIndex]="p.color_index" [anonymised]="p.anonymised" size="lg" />
          <span class="min-w-0">{{ p.display_name }}</span>
        </span>
      </pf-page-header>

      <pf-split reverseOnMobile>
        <ng-container main>
          <pf-card>
            <pf-card-header title="About this idea" />
            <pf-card-body class="space-y-4">
              @if (p.summary) {
                <p class="whitespace-pre-wrap text-[14px] leading-relaxed text-fg">{{ p.summary }}</p>
              } @else {
                <p class="text-[13.5px] text-fg-muted">This team has not written a summary yet.</p>
              }
              @if (p.highlights.length > 0) {
                <div>
                  <h3 class="mb-2 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Highlights</h3>
                  <ul class="space-y-2">
                    @for (h of p.highlights; track $index; let i = $index) {
                      <li class="flex gap-2.5 text-[13.5px] leading-relaxed">
                        <span class="num mt-px inline-flex size-5 shrink-0 items-center justify-center rounded-full bg-surface-3 text-[11.5px] font-medium text-fg-muted">{{ i + 1 }}</span>
                        <span>{{ h }}</span>
                      </li>
                    }
                  </ul>
                </div>
              }
            </pf-card-body>
          </pf-card>

          <pf-card>
            <pf-card-header title="Pitch materials"><pf-icon-tile icon><svg lucideVideo></svg></pf-icon-tile></pf-card-header>
            <pf-card-body class="space-y-4">
              @if (embed(); as src) {
                <div class="aspect-video w-full overflow-hidden rounded-[var(--r)] border border-line bg-sunken">
                  <iframe
                    [src]="src"
                    [title]="'Pitch video from ' + p.display_name"
                    class="size-full"
                    loading="lazy"
                    allow="accelerometer; encrypted-media; gyroscope; picture-in-picture; fullscreen"
                    allowfullscreen
                    referrerpolicy="strict-origin-when-cross-origin"
                  ></iframe>
                </div>
              } @else if (p.video_url) {
                <a pfButton variant="secondary" [href]="p.video_url" target="_blank" rel="noopener noreferrer"><svg lucideExternalLink></svg>Watch the pitch video</a>
              } @else {
                <p class="text-[13.5px] text-fg-muted">This team has not added a video.</p>
              }

              <div class="flex flex-wrap gap-2">
                @if (p.proposal_available) {
                  <button pfButton variant="secondary" (click)="proposalOpen.set(true)"><svg lucideBookOpen></svg>Read the full proposal</button>
                }
                @if (p.slides_available && p.submission_id) {
                  <a pfButton variant="secondary" [href]="'/api/files/submission/' + p.submission_id + '/slides'" target="_blank" rel="noopener noreferrer">
                    <svg lucidePresentation></svg>Open the slides
                  </a>
                }
              </div>
              @if (!p.proposal_available && p.proposal_note) {
                <p class="text-[13px] text-fg-muted">{{ p.proposal_note }}</p>
              }
              @if (p.proposal_available) {
                <p class="text-[12.5px] text-fg-subtle">Version {{ p.proposal_version }}, {{ num(p.proposal_word_count) }} words.</p>
              }
            </pf-card-body>
          </pf-card>

          @if (p.members; as members) {
            <pf-card>
              <pf-card-header title="Team members" />
              <pf-card-body>
                <ul class="divide-y divide-line">
                  @for (m of members; track m.name) {
                    <li class="flex items-center justify-between gap-3 py-2 text-[13.5px] first:pt-0 last:pb-0">
                      <span class="font-medium">{{ m.name }}</span>
                      <span class="flex items-center gap-2 text-fg-muted">
                        @if (m.is_lead) {
                          <pf-badge>Lead</pf-badge>
                        }
                        @if (m.email) {
                          <span class="hidden sm:inline">{{ m.email }}</span>
                        }
                      </span>
                    </li>
                  }
                </ul>
              </pf-card-body>
            </pf-card>
          } @else {
            <pf-notice tone="neutral" title="Team members are hidden">Names are kept private in this campaign so pitches are judged on their ideas.</pf-notice>
          }
        </ng-container>

        <ng-container aside>
          <pf-card>
            <pf-card-header title="Funding"><pf-icon-tile icon tone="funding"><svg lucideTrendingUp></svg></pf-icon-tile></pf-card-header>
            <pf-card-body class="space-y-4">
              @if (p.totals_visible && p.funding) {
                <div class="grid grid-cols-2 gap-4">
                  <pf-stat label="Raised" [value]="money(p.funding.total)" tone="funding" [flashKey]="p.funding.total" />
                  <pf-stat label="Backers" [value]="num(p.funding.backers)" [flashKey]="p.funding.backers" />
                </div>
              } @else {
                <p class="text-[13.5px] text-fg-muted">Funding totals are hidden for now.</p>
              }
              <p class="text-[12.5px] text-fg-subtle">{{ p.funding_note }}</p>

              @if (p.is_mine) {
                <pf-notice tone="primary" title="This is your team's pitch">
                  You cannot invest in your own team. {{ role() === 'student' ? 'Edit the pitch from your project room.' : '' }}
                </pf-notice>
              } @else if (p.position; as position) {
                @if (position.can_invest) {
                  <button pfButton block (click)="investOpen.set(true)"><svg lucideCoins></svg>{{ position.invested > 0 ? 'Add to your investment' : 'Invest in this team' }}</button>
                } @else {
                  <pf-notice [tone]="position.reason_code === 'CAP_REACHED' ? 'warning' : 'neutral'" title="You cannot invest right now">
                    {{ position.reason ?? 'Investing is not open.' }}
                  </pf-notice>
                }
              }
            </pf-card-body>
          </pf-card>

          @if (p.position && !p.is_mine) {
            <pf-position-card [cid]="cid()" [pitch]="p" />
          }

          @if (p.backers_visible && p.backers; as backers) {
            <pf-card>
              <pf-card-header title="Who backed this team" [description]="backerCount(backers.length)" />
              <pf-card-body>
                @if (backers.length === 0) {
                  <p class="text-[13.5px] text-fg-muted">Nobody has backed this team yet.</p>
                } @else {
                  <dl class="grid grid-cols-[minmax(120px,40%)_1fr] gap-y-2 text-[13.5px]">
                    @for (b of backers; track $index) {
                      <dt class="pr-4 text-fg-muted">{{ b.name }} <span class="text-fg-subtle">({{ b.kind }})</span></dt>
                      <dd class="num min-w-0 font-medium text-fg">{{ money(b.amount) }}</dd>
                    }
                  </dl>
                }
              </pf-card-body>
            </pf-card>
          }

          @if (p.low_visibility && p.is_mine) {
            <pf-notice tone="warning" title="Low visibility is on">
              External investors do not see your pitch. Classmates and your lecturer still do.{{
                campaign.data()?.external_investors_enabled === false ? ' This campaign has no external investors, so this only matters if your lecturer invites them.' : ''
              }}
            </pf-notice>
          }
        </ng-container>
      </pf-split>

      <pf-proposal-drawer [tid]="tid()" [(open)]="proposalOpen" />
      @if (investOpen() && p.position) {
        <pf-invest-dialog [cid]="cid()" [pitch]="p" (closed)="investOpen.set(false)" />
      }
    } @else {
      <pf-notice tone="danger" title="We could not open this pitch">
        {{ errorMessage(query.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="query.refetch()">Try again</button>
      </pf-notice>
    }
  `,
})
export class PitchPage {
  private readonly sanitizer = inject(DomSanitizer);
  /** Route parameters :cid and :tid, and the role from the route data. */
  readonly cid = input.required<string>();
  readonly tid = input.required<string>();
  readonly role = input.required<ParticipantRole>();
  protected readonly money = money;
  protected readonly num = num;
  protected readonly errorMessage = errorMessage;
  protected readonly campaign = injectParticipantCampaign(this.cid);
  protected readonly query = injectPitch(this.tid);
  protected readonly investOpen = signal(false);
  protected readonly proposalOpen = signal(false);
  protected readonly root = computed(() => base(this.role(), this.cid()));
  protected readonly status = computed(() => this.campaign.data()?.status ?? this.query.data()?.campaign_status);

  /** The video player address, trusted only for the known video hosts over https. */
  protected readonly embed = computed<SafeResourceUrl | null>(() => {
    const url = this.query.data()?.embed_url;
    if (!url) return null;
    try {
      const u = new URL(url);
      if (u.protocol !== 'https:' || !EMBED_HOSTS.includes(u.hostname)) return null;
      return this.sanitizer.bypassSecurityTrustResourceUrl(u.toString());
    } catch {
      return null;
    }
  });

  constructor() {
    injectCrumbs(() => [{ label: 'Browse teams', href: `${this.root()}/browse` }, { label: this.query.data()?.display_name ?? 'Pitch' }]);
  }

  protected backerCount(n: number): string {
    return pluralize(n, 'backer');
  }
}
