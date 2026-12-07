import { ChangeDetectionStrategy, Component, computed, effect, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LucideArrowRight, LucideEyeOff, LucideSearch, LucideUsers } from '@lucide/angular';
import { errorMessage } from '../../core/api';
import { money, num } from '../../core/format';
import {
  base,
  injectPitches,
  type BrowseFilter,
  type ParticipantRole,
  type PitchBrowse,
  type PitchBrowseCard,
  type SortKey,
} from '../../core/queries/participant';
import { pluralize } from '../../core/utils';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody } from '../../ui/card';
import { Meter, Stat, StatRow } from '../../ui/data';
import { EmptyState, Notice, Skeleton } from '../../ui/feedback';
import { Input, InputGroup, Segmented } from '../../ui/field';
import { TeamMark } from '../../ui/identity';

/** The pitches route refuses a longer search (q, max_length=100). */
const SEARCH_MAX = 100;

@Component({
  selector: 'pf-pitch-card',
  imports: [RouterLink, Badge, Card, CardBody, Meter, TeamMark, LucideArrowRight, LucideEyeOff],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex w-full' },
  template: `
    @let c = card();
    <pf-card class="relative flex w-full flex-col transition-colors duration-150 focus-within:border-primary hover:border-line-strong">
      <pf-card-body class="flex flex-1 flex-col gap-3">
        <div class="flex items-start gap-3">
          <pf-team-mark [name]="c.display_name" [code]="c.code" [colorIndex]="c.color_index" [anonymised]="c.anonymised" size="md" />
          <div class="min-w-0 flex-1">
            <h3 class="truncate text-[15px] font-semibold leading-tight">
              <a [routerLink]="href()" class="after:absolute after:inset-0 focus-visible:outline-none">{{ c.display_name }}</a>
            </h3>
            <p class="mt-0.5 line-clamp-2 text-[13px] text-fg-muted">{{ c.idea }}</p>
          </div>
        </div>

        @if (c.is_mine || c.my_investment > 0 || c.at_cap || c.low_visibility) {
          <div class="flex flex-wrap gap-1.5">
            @if (c.is_mine) {
              <pf-badge tone="primary">Your team</pf-badge>
            }
            @if (c.my_investment > 0) {
              <pf-badge tone="funding">Backed</pf-badge>
            }
            @if (c.at_cap) {
              <pf-badge tone="warning">At cap</pf-badge>
            }
            @if (c.low_visibility) {
              <pf-badge tone="neutral"><svg lucideEyeOff></svg>Low visibility</pf-badge>
            }
          </div>
        }

        <p class="line-clamp-3 text-[13.5px] leading-relaxed text-fg">{{ c.summary || 'This team has not written a summary yet.' }}</p>

        <div class="mt-auto space-y-2 pt-1">
          @if (c.funding; as f) {
            <div>
              <pf-meter [value]="f.total" [max]="scaleMax() > 1 ? scaleMax() : 1" tone="funding" size="sm" [label]="'Funding for ' + c.display_name" />
              <div class="mt-1.5 flex justify-between text-[12.5px]">
                <span class="num font-medium text-funding">{{ money(f.total) }}</span>
                <span class="text-fg-muted">{{ backers(f.backers) }}</span>
              </div>
            </div>
          } @else if (!totalsVisible()) {
            <p class="flex items-center gap-1.5 text-[12.5px] text-fg-subtle"><svg lucideEyeOff class="size-3.5" aria-hidden="true"></svg> Funding totals are hidden for now.</p>
          }
          @if (c.my_investment > 0) {
            <p class="text-[12.5px] text-fg-muted">You put in <span class="num font-medium text-fg">{{ money(c.my_investment) }}</span></p>
          }
        </div>
      </pf-card-body>
      <div class="flex items-center justify-between border-t border-line px-4 py-2.5 sm:px-5">
        <span class="text-[12.5px] text-fg-subtle">{{ c.has_video ? 'Video included' : 'No video yet' }}</span>
        <span class="inline-flex items-center gap-1 text-[13px] font-medium text-link">View pitch <svg lucideArrowRight class="size-3.5" aria-hidden="true"></svg></span>
      </div>
    </pf-card>
  `,
})
export class PitchCard {
  readonly card = input.required<PitchBrowseCard>();
  readonly href = input.required<string>();
  /** Largest team total on the page, so the meters are comparable. */
  readonly scaleMax = input(0);
  readonly totalsVisible = input(true);
  protected readonly money = money;
  protected backers(n: number): string {
    return pluralize(n, 'backer');
  }
}

@Component({
  selector: 'pf-wallet-strip',
  imports: [Card, CardBody, Meter, Stat, StatRow],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (data().wallet; as w) {
      <pf-card>
        <pf-card-body class="grid gap-5 lg:grid-cols-[1fr_minmax(260px,360px)] lg:items-center">
          <pf-stat-row>
            <pf-stat label="In your wallet" [amount]="w.balance" tone="funding" />
            <pf-stat label="Invested" [value]="money(w.invested)" />
            <pf-stat label="Teams backed" [value]="w.distinct_teams" [hint]="(w.complete ? 'Wallet complete, ' : '') + 'minimum ' + w.min_required" />
          </pf-stat-row>
          <div>
            <pf-meter [value]="w.distinct_teams" [max]="w.min_required > 1 ? w.min_required : 1" [tone]="w.complete ? 'funding' : 'primary'" label="Teams backed so far" />
            <p class="mt-1.5 text-[12.5px] text-fg-muted">
              {{
                w.complete
                  ? 'You have backed enough teams. Your wallet counts.'
                  : 'Back at least ' + teams(w.min_required) + ' to complete your wallet. ' + (w.min_required - w.distinct_teams) + ' to go.'
              }}
            </p>
          </div>
        </pf-card-body>
      </pf-card>
    }
  `,
})
export class WalletStrip {
  readonly data = input.required<PitchBrowse>();
  protected readonly money = money;
  protected teams(n: number): string {
    return pluralize(n, 'team');
  }
}

@Component({
  selector: 'pf-pitch-grid',
  imports: [Button, Card, EmptyState, Notice, Skeleton, Input, InputGroup, Segmented, PitchCard, WalletStrip, LucideSearch],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block space-y-5', '[attr.aria-busy]': 'query.isLoading() || null' },
  template: `
    @if (query.data(); as data) {
      <pf-wallet-strip [data]="data" />
      @if (!data.can_invest && data.invest_note) {
        <pf-notice tone="info" title="Investing is not open to you right now">{{ data.invest_note }}</pf-notice>
      }
    } @else if (query.isLoading()) {
      <pf-skeleton class="h-24" />
    }

    <!-- The search and filter bar stays on screen while loading and after an error, so the viewer can change the search. -->
    <div class="flex flex-col gap-3 lg:flex-row lg:items-center">
      <div class="lg:w-80">
        <pf-input-group>
          <svg leading lucideSearch></svg>
          <input
            pfInput
            type="search"
            placeholder="Search ideas and summaries"
            aria-label="Search pitches"
            [maxLength]="searchMax"
            [value]="search()"
            (input)="search.set($any($event.target).value)"
          />
        </pf-input-group>
      </div>
      <pf-segmented label="Filter pitches" [(value)]="filter" [options]="filterOptions" />
      @if (query.data(); as data) {
        <div class="flex items-center gap-2 lg:ml-auto">
          <label for="pitch-sort" class="text-[13px] text-fg-muted">Sort by</label>
          <select pfInput id="pitch-sort" class="!w-48" (change)="sort.set($any($event.target).value)">
            @for (o of data.sort_options; track o.key) {
              <option [value]="o.key" [selected]="o.key === (sort() || data.sort)">{{ o.label }}</option>
            }
          </select>
        </div>
      }
    </div>

    @if (query.isLoading()) {
      <div class="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        @for (i of [1, 2, 3, 4, 5, 6]; track i) {
          <pf-skeleton class="h-56" />
        }
      </div>
    } @else if (query.data(); as data) {
      <div class="flex flex-wrap items-center justify-between gap-2 text-[13px] text-fg-muted" aria-live="polite">
        <span>Showing <span class="num font-medium text-fg">{{ num(data.teams.length) }}</span> of {{ pluralize(data.total_teams, 'team') }}</span>
        <span>{{ data.funding_note }}</span>
      </div>
      @if (data.sort_note) {
        <pf-notice tone="neutral">{{ data.sort_note }}</pf-notice>
      }
      @if (data.teams.length === 0) {
        <pf-card>
          <pf-empty-state [icon]="usersIcon" [title]="filtering() ? 'No pitches match' : 'No pitches to show yet'">
            {{ filtering() ? 'Try a different word, or show every team again.' : 'Pitches appear here as soon as teams write their idea.' }}
            @if (filtering()) {
              <button action pfButton variant="secondary" (click)="search.set(''); filter.set('all')">Clear search and filter</button>
            }
          </pf-empty-state>
        </pf-card>
      } @else {
        <ul class="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          @for (t of data.teams; track t.team_id) {
            <li class="flex">
              <pf-pitch-card [card]="t" [href]="teamHref(t.team_id)" [scaleMax]="scaleMax()" [totalsVisible]="data.totals_visible" />
            </li>
          }
        </ul>
      }
    } @else {
      <pf-notice tone="danger" title="We could not load the pitches">
        {{ errorMessage(query.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="query.refetch()">Try again</button>
      </pf-notice>
    }
  `,
})
export class PitchGrid {
  readonly cid = input.required<string>();
  readonly role = input.required<ParticipantRole>();
  protected readonly num = num;
  protected readonly pluralize = pluralize;
  protected readonly errorMessage = errorMessage;
  protected readonly usersIcon = LucideUsers;
  protected readonly searchMax = SEARCH_MAX;
  protected readonly filterOptions: { value: BrowseFilter; label: string }[] = [
    { value: 'all', label: 'All' },
    { value: 'backed', label: 'Backed' },
    { value: 'not_backed', label: 'Not yet' },
  ];
  protected readonly search = signal('');
  private readonly q = signal('');
  protected readonly filter = signal<BrowseFilter>('all');
  protected readonly sort = signal<SortKey | ''>('');
  protected readonly query = injectPitches(this.cid, () => ({ q: this.q(), filter: this.filter(), sort: this.sort() }));
  protected readonly scaleMax = computed(() => Math.max(0, ...(this.query.data()?.teams ?? []).map((t) => t.funding?.total ?? 0)));
  protected readonly filtering = computed(() => this.q() !== '' || this.filter() !== 'all');

  constructor() {
    // Search after a short pause in typing.
    effect((onCleanup) => {
      const value = this.search().trim().slice(0, SEARCH_MAX);
      const t = setTimeout(() => this.q.set(value), 250);
      onCleanup(() => clearTimeout(t));
    });
  }

  protected teamHref(teamId: string): string {
    return `${base(this.role(), this.cid())}/teams/${teamId}`;
  }
}
