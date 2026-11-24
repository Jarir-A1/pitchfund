import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { QueryClient, injectMutation } from '@tanstack/angular-query';
import { LucideCheck, LucideClipboardList, LucideCopy, LucideEyeOff, LucideTrendingUp, LucideUsers } from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../../core/api';
import { date, money, num, pct, relative } from '../../../core/format';
import { injectParticipantRubric, injectPitch, type CampaignDetail, type TeamRoom } from '../../../core/queries/participant';
import { ToastService } from '../../../core/toast';
import { cn } from '../../../core/utils';
import { Badge } from '../../../ui/badge';
import { Button } from '../../../ui/button';
import { Card, CardBody, CardHeader, IconTile } from '../../../ui/card';
import { Stat } from '../../../ui/data';
import { Dialog } from '../../../ui/dialog';
import { EmptyState, Notice, Skeleton } from '../../../ui/feedback';
import { Autofocus, Field, Input, Switch } from '../../../ui/field';
import { Avatar } from '../../../ui/identity';

/* ----------------------------------------------------------------------------- timeline */

const STEPS: { key: string; title: string; text: string; at: keyof CampaignDetail['timeline'] }[] = [
  { key: 'open', title: 'Open', text: 'Upload your proposal, slides and video. Use the Pitch Coach as often as you need.', at: 'opened_at' },
  { key: 'funding', title: 'Funding', text: 'Classmates and investors back teams with virtual dollars. You back other teams too.', at: 'funding_started_at' },
  { key: 'locked', title: 'Locked', text: 'Everything is frozen. The AI Judge reads each proposal and quotes its evidence.', at: 'locked_at' },
  { key: 'review', title: 'In review', text: 'Your lecturer checks every quote the AI Judge used and decides the awards.', at: 'review_started_at' },
  { key: 'published', title: 'Published', text: 'Awards are announced. You see your scorecard and your ranking.', at: 'published_at' },
];
const ORDER = ['draft', 'open', 'funding', 'locked', 'review', 'published', 'archived'];

@Component({
  selector: 'pf-lifecycle-timeline',
  imports: [Card, CardBody, CardHeader, LucideCheck],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header title="What happens next" [description]="campaign().status_description" />
      <pf-card-body>
        <ol class="space-y-0">
          @for (s of steps(); track s.key; let i = $index, last = $last) {
            <li class="relative flex gap-3 pb-5 last:pb-0" [attr.aria-current]="s.state === 'current' ? 'step' : null">
              @if (!last) {
                <span class="absolute left-[10px] top-6 h-[calc(100%-18px)] w-px bg-line" aria-hidden="true"></span>
              }
              <span [class]="dotClass(s.state)" aria-hidden="true">
                @if (s.state === 'done') {
                  <svg lucideCheck class="size-3" [strokeWidth]="3"></svg>
                } @else {
                  <span class="num">{{ i + 1 }}</span>
                }
              </span>
              <div class="min-w-0">
                <div class="flex flex-wrap items-center gap-2">
                  <h3 [class]="s.state === 'todo' || s.state === 'skipped' ? 'text-[13.5px] font-semibold text-fg-muted' : 'text-[13.5px] font-semibold'">{{ s.title }}</h3>
                  @if (s.state === 'current') {
                    <span class="text-[12px] font-medium text-link">You are here</span>
                  }
                  @if (s.state === 'skipped') {
                    <span class="text-[12px] text-fg-subtle">Not reached</span>
                  }
                  @if (s.when && s.state !== 'todo') {
                    <span class="text-[12px] text-fg-subtle">{{ date(s.when) }}</span>
                  }
                </div>
                <p class="text-[13px] text-fg-muted">{{ s.text }}</p>
              </div>
            </li>
          }
        </ol>
      </pf-card-body>
    </pf-card>
  `,
})
export class LifecycleTimeline {
  readonly campaign = input.required<CampaignDetail>();
  protected readonly date = date;
  protected readonly steps = computed(() => {
    const c = this.campaign();
    const current = ORDER.indexOf(c.status);
    // A campaign can be archived early, so an archived campaign only ticks the steps it really reached.
    const archived = c.status === 'archived';
    return STEPS.map((s) => {
      const idx = ORDER.indexOf(s.key);
      const when = c.timeline[s.at] as string | null;
      const state = archived && !when ? 'skipped' : idx < current ? 'done' : idx === current ? 'current' : 'todo';
      return { ...s, when, state };
    });
  });

  protected dotClass(state: string): string {
    return cn(
      'relative mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border text-[10px]',
      state === 'done' && 'border-success bg-success text-on-fill',
      state === 'current' && 'border-primary bg-primary text-on-fill',
      (state === 'todo' || state === 'skipped') && 'border-line-strong bg-surface text-fg-subtle',
    );
  }
}

/* ----------------------------------------------------------------------------- funding */

/** Funding for the student's own team, honouring the campaign's visibility rules (FR17, FR18). */
@Component({
  selector: 'pf-funding-card',
  imports: [Card, CardBody, CardHeader, IconTile, Stat, Notice, Skeleton, LucideTrendingUp],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header title="Funding" description="Updates the moment somebody backs you.">
        <pf-icon-tile icon tone="funding"><svg lucideTrendingUp></svg></pf-icon-tile>
      </pf-card-header>
      <pf-card-body class="space-y-4">
        @if (query.isLoading()) {
          <pf-skeleton class="h-16" />
        }
        @if (query.isError()) {
          <pf-notice tone="danger" title="We could not load funding">{{ errorMessage(query.error()) }}</pf-notice>
        }
        @if (query.data(); as p) {
          @if (p.totals_visible && p.funding) {
            <div class="grid grid-cols-2 gap-4">
              <pf-stat label="Raised" [value]="money(p.funding.total)" tone="funding" [flashKey]="p.funding.total" />
              <pf-stat label="Backers" [value]="num(p.funding.backers)" [flashKey]="p.funding.backers" />
            </div>
          } @else {
            <pf-notice tone="neutral" [icon]="eyeOffIcon" title="Funding totals are hidden">{{ p.funding_note }}</pf-notice>
          }
          @if (p.totals_visible) {
            <p class="text-[12.5px] text-fg-subtle">{{ p.funding_note }}</p>
          }
          @if (p.backers_visible && p.backers && p.backers.length > 0) {
            <div>
              <h3 class="mb-2 text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Backers</h3>
              <dl class="grid grid-cols-[minmax(120px,40%)_1fr] gap-y-2 text-[13.5px]">
                @for (b of p.backers; track $index) {
                  <dt class="pr-4 text-fg-muted">{{ b.name }}@if (b.last_at) {<span class="text-fg-subtle"> · {{ relative(b.last_at) }}</span>}</dt>
                  <dd class="num min-w-0 font-medium text-fg">{{ money(b.amount) }}</dd>
                }
              </dl>
            </div>
          }
          @if (p.backers_visible && p.backers && p.backers.length === 0 && p.totals_visible) {
            <p class="text-[13px] text-fg-muted">Nobody has backed your team yet.</p>
          }
          @if (!p.backers_visible && p.totals_visible && (p.funding?.backers ?? 0) > 0) {
            <p class="text-[12.5px] text-fg-muted">Backers stay anonymous in this campaign. You see how many, not who.</p>
          }
        }
      </pf-card-body>
    </pf-card>
  `,
})
export class FundingCard {
  readonly tid = input.required<string>();
  protected readonly money = money;
  protected readonly num = num;
  protected readonly relative = relative;
  protected readonly errorMessage = errorMessage;
  protected readonly eyeOffIcon = LucideEyeOff;
  protected readonly query = injectPitch(this.tid);
}

/* ----------------------------------------------------------------------------- rubric */

@Component({
  selector: 'pf-room-rubric-card',
  imports: [Card, CardBody, CardHeader, IconTile, EmptyState, Notice, Skeleton, LucideClipboardList],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header title="What you are marked on" [description]="query.data()?.rubric?.source_filename ? 'Straight from ' + query.data()!.rubric!.source_filename : 'Your lecturer\\'s rubric'">
        <pf-icon-tile icon tone="primary"><svg lucideClipboardList></svg></pf-icon-tile>
      </pf-card-header>
      <pf-card-body class="space-y-3">
        @if (query.isLoading()) {
          <pf-skeleton class="h-12" />
          <pf-skeleton class="h-12" />
          <pf-skeleton class="h-12" />
        }
        @if (query.isError()) {
          <pf-notice tone="danger" title="We could not load the rubric">{{ errorMessage(query.error()) }}</pf-notice>
        }
        @if (query.data() && criteria().length === 0) {
          <pf-empty-state compact [icon]="clipboardIcon" title="The rubric is not published yet">Your lecturer has not confirmed it. It will appear here.</pf-empty-state>
        }
        @if (criteria().length > 0) {
          <ul class="space-y-2">
            @for (c of criteria(); track c.id) {
              <li>
                <details class="group rounded-[var(--r)] border border-line">
                  <summary class="flex cursor-pointer list-none items-start gap-3 px-3 py-2.5 [&::-webkit-details-marker]:hidden">
                    <span class="min-w-0 flex-1">
                      <span class="block text-[13.5px] font-medium">{{ c.title }}</span>
                      <span class="text-[12.5px] text-fg-muted">
                        Up to <span class="num">{{ num(c.max_score) }}</span> marks
                        @if (totalWeight() > 0) {
                          · <span class="num">{{ pct(c.weight, totalWeight()) }}</span> of the total
                        }
                      </span>
                    </span>
                    <span class="mt-0.5 text-[12px] text-fg-subtle group-open:hidden">Read</span>
                    <span class="mt-0.5 hidden text-[12px] text-fg-subtle group-open:inline">Hide</span>
                  </summary>
                  <div class="space-y-2 border-t border-line px-3 py-2.5">
                    <p class="quote whitespace-pre-line text-[13.5px] text-fg">{{ c.descriptor }}</p>
                  </div>
                </details>
              </li>
            }
          </ul>
        }
      </pf-card-body>
    </pf-card>
  `,
})
export class RoomRubricCard {
  readonly cid = input.required<string>();
  protected readonly num = num;
  protected readonly pct = pct;
  protected readonly errorMessage = errorMessage;
  protected readonly clipboardIcon = LucideClipboardList;
  protected readonly query = injectParticipantRubric(this.cid);
  protected readonly criteria = computed(() => {
    const rubric = this.query.data()?.rubric;
    return rubric && rubric.status === 'confirmed' ? [...rubric.criteria].sort((a, b) => a.position - b.position) : [];
  });
  protected readonly totalWeight = computed(() => this.criteria().reduce((s, c) => s + c.weight, 0));
}

/* ----------------------------------------------------------------------------- team */

@Component({
  selector: 'pf-low-visibility',
  imports: [Switch, Dialog, Button, Field, Input, Autofocus],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-switch
      [checked]="room().low_visibility"
      controlled
      (requested)="onRequested($event)"
      [disabled]="!room().permissions.can_set_low_visibility || change.isPending()"
      label="Low visibility"
      [description]="
        room().campaign.external_investors_enabled
          ? 'When it is on, external investors do not see your pitch. Classmates and your lecturer still do.'
          : 'When it is on, external investors do not see your pitch. This campaign has none, so it only matters if your lecturer invites them.'
      "
    />
    <pf-dialog
      [open]="open()"
      (openChange)="!change.isPending() && open.set($event)"
      title="Switch on low visibility"
      description="Tell your lecturer why. The reason is saved in the audit log."
      size="sm"
      form
      (submitted)="submit()"
    >
      <pf-field label="Reason" htmlFor="lv-reason" [error]="error()" required>
        <textarea
          pfInput
          pfAutofocus
          id="lv-reason"
          rows="3"
          maxlength="500"
          [value]="reason()"
          [invalid]="!!error()"
          (input)="reason.set($any($event.target).value)"
          placeholder="For example: our idea is not ready to be shared outside the class."
        ></textarea>
      </pf-field>
      <ng-container footer>
        <button pfButton type="button" variant="secondary" (click)="open.set(false)" [disabled]="change.isPending()">Cancel</button>
        <button pfButton type="submit" [loading]="change.isPending()">Switch on</button>
      </ng-container>
    </pf-dialog>
  `,
})
export class LowVisibility {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  readonly room = input.required<TeamRoom>();
  protected readonly open = signal(false);
  protected readonly reason = signal('');
  protected readonly error = signal<string | null>(null);

  protected readonly change = injectMutation(() => ({
    mutationFn: (v: { enabled: boolean; reason?: string }) => this.api.post(`/teams/${this.room().team_id}/low-visibility`, v),
    onSuccess: (_d: unknown, v: { enabled: boolean; reason?: string }) => {
      this.toast.success(v.enabled ? 'Low visibility is on.' : 'Low visibility is off.');
      this.open.set(false);
      this.reason.set('');
      this.error.set(null);
      void this.qc.invalidateQueries({ queryKey: ['room', this.room().team_id] });
      void this.qc.invalidateQueries({ queryKey: ['pitches', this.room().campaign.id] });
    },
    onError: (e: Error) => {
      if (e instanceof ApiError && e.field === 'reason') this.error.set(e.message);
      else {
        this.error.set(errorMessage(e));
        this.toast.error(errorMessage(e));
      }
    },
  }));

  protected onRequested(on: boolean): void {
    if (on) {
      this.error.set(null);
      this.open.set(true);
    } else {
      this.change.mutate({ enabled: false });
    }
  }

  protected submit(): void {
    if (this.reason().trim().length < 3) {
      this.error.set('Give a short reason.');
      return;
    }
    this.change.mutate({ enabled: true, reason: this.reason().trim() });
  }
}

@Component({
  selector: 'pf-team-card',
  imports: [Card, CardBody, CardHeader, IconTile, Badge, Button, Avatar, LowVisibility, LucideUsers, LucideCheck, LucideCopy],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let r = room();
    <pf-card>
      <pf-card-header title="Your team" [description]="r.members.length + ' ' + (r.members.length === 1 ? 'member' : 'members')">
        <pf-icon-tile icon><svg lucideUsers></svg></pf-icon-tile>
      </pf-card-header>
      <pf-card-body class="space-y-4">
        <ul class="divide-y divide-line">
          @for (m of r.members; track m.user_id) {
            <li class="flex items-center gap-3 py-2 first:pt-0 last:pb-0">
              <pf-avatar [name]="m.full_name" size="sm" />
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-1.5 text-[13.5px] font-medium">
                  <span class="truncate">{{ m.full_name }}</span>
                  @if (m.is_me) {
                    <pf-badge tone="primary">You</pf-badge>
                  }
                  @if (m.role_in_team === 'lead') {
                    <pf-badge>Lead</pf-badge>
                  }
                  @if (!m.activated) {
                    <pf-badge tone="warning">Not signed in yet</pf-badge>
                  }
                </div>
                <div class="truncate text-[12.5px] text-fg-muted">{{ m.email }}</div>
              </div>
            </li>
          }
        </ul>

        <div class="rounded-[var(--r)] border border-line bg-surface-2 p-3">
          <div class="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Join code</div>
          <div class="mt-1 flex items-center justify-between gap-3">
            <code class="num font-mono text-[16px] font-semibold tracking-wider">{{ r.join_code }}</code>
            <button pfButton size="sm" variant="secondary" (click)="copy()">
              @if (copied()) {
                <svg lucideCheck></svg>
              } @else {
                <svg lucideCopy></svg>
              }
              {{ copied() ? 'Copied' : 'Copy' }}
            </button>
          </div>
          <p class="mt-1.5 text-[12.5px] text-fg-muted">A teammate enters this code on the join page to get into the room.</p>
        </div>

        <pf-low-visibility [room]="r" />
      </pf-card-body>
    </pf-card>
  `,
})
export class TeamCard {
  private readonly toast = inject(ToastService);
  readonly room = input.required<TeamRoom>();
  protected readonly copied = signal(false);

  protected async copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(this.room().join_code);
      this.copied.set(true);
      this.toast.success('Join code copied.');
      setTimeout(() => this.copied.set(false), 2000);
    } catch {
      this.toast.error('Could not copy. Select the code and copy it yourself.');
    }
  }
}
