import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { QueryClient, injectMutation } from '@tanstack/angular-query';
import { LucideArrowRight, LucideBriefcase, LucideChevronRight, LucideMailOpen, LucideSearch, LucideUsers } from '@lucide/angular';
import { Api } from '../../core/api';
import type { components } from '../../core/api-types';
import { AuthService, ME_KEY, type Membership } from '../../core/auth';
import type { ParticipantRole } from '../../core/queries/participant';
import { ToastService } from '../../core/toast';
import { injectParticipantCampaign } from '../../features/participant/campaign-layout';
import { PitchGrid } from '../../features/participant/pitch-grid';
import { injectCrumbs } from '../../shell/shell-state';
import { StatusBadge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader, IconTile } from '../../ui/card';
import { EmptyState, Notice, Skeleton } from '../../ui/feedback';
import { Autofocus, Field, Input } from '../../ui/field';
import { PageHeader } from '../../ui/page';

type JoinOut = components['schemas']['JoinTeamOut'];

/** Live campaigns first, archived ones after. */
function sorted(memberships: Membership[]): Membership[] {
  return [...memberships].sort((a, b) => Number(a.status === 'archived') - Number(b.status === 'archived'));
}

/* ----------------------------------------------------------------------------- join */

@Component({
  selector: 'pf-join-card',
  imports: [Button, Card, CardBody, CardHeader, IconTile, Notice, Field, Input, Autofocus, LucideUsers, LucideArrowRight],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header [title]="title()" description="Your lecturer or team leader gives you a code that looks like PF-7K2M9Q4X.">
        <pf-icon-tile icon tone="primary"><svg lucideUsers></svg></pf-icon-tile>
      </pf-card-header>
      <form (submit)="submit($event)" novalidate>
        <pf-card-body class="space-y-4">
          @if (!emailVerified()) {
            @if (emailService()) {
              <pf-notice tone="warning" title="Confirm your email first.">
                You can only join a team after your university email is confirmed. Open the link we emailed you.
              </pf-notice>
            } @else {
              <pf-notice tone="warning" title="Confirm your account first.">
                Open the invitation link your lecturer sent you. Lecturers send it when they add you to a team, and
                opening it confirms your account. No link yet? Ask your lecturer to add you.
              </pf-notice>
            }
          }
          <pf-field label="Join code" htmlFor="join-code" [error]="error()">
            <input
              pfInput
              id="join-code"
              [pfAutofocus]="autofocus()"
              autocomplete="off"
              autocapitalize="characters"
              spellcheck="false"
              placeholder="PF-XXXXXXXX"
              class="font-mono uppercase tracking-wide"
              [value]="code()"
              [invalid]="!!error()"
              (input)="code.set($any($event.target).value); error.set(null)"
            />
          </pf-field>
          <button pfButton type="submit" [loading]="join.isPending()">Join team<svg lucideArrowRight class="order-last"></svg></button>
        </pf-card-body>
      </form>
    </pf-card>
    <p class="mt-4 text-[13px] text-fg-muted">No code yet? Ask your lecturer to add you to a team, or ask a teammate to share theirs.</p>
  `,
})
export class JoinCard {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);
  readonly title = input('Join a team');
  readonly autofocus = input(false);
  readonly emailVerified = input(true);
  /** False when the server shows links on screen instead of emailing them (no email service). */
  readonly emailService = input(true);
  protected readonly code = signal('');
  protected readonly error = signal<string | null>(null);

  protected readonly join = injectMutation(() => ({
    mutationFn: () => this.api.post<JoinOut>('/auth/join', { join_code: this.code().trim().toUpperCase() }),
    onSuccess: async (r: JoinOut) => {
      this.toast.success(`You joined ${r.team_name}.`);
      await this.qc.invalidateQueries({ queryKey: ME_KEY });
      await this.router.navigateByUrl(`/student/c/${r.campaign_id}/room`, { replaceUrl: true });
    },
    onError: (err: Error) => this.error.set(err.message || 'Could not join the team.'),
  }));

  protected submit(e: Event): void {
    e.preventDefault();
    if (this.code().trim().length < 3) {
      this.error.set('Enter the join code your team leader shared.');
      return;
    }
    this.error.set(null);
    this.join.mutate();
  }
}

@Component({
  selector: 'pf-campaign-list',
  imports: [RouterLink, Card, CardHeader, IconTile, StatusBadge, LucideBriefcase, LucideSearch, LucideChevronRight],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header title="My campaigns" [description]="role() === 'student' ? 'Each campaign you take part in.' : 'Each campaign you were invited to.'">
        @if (role() === 'student') {
          <pf-icon-tile icon><svg lucideBriefcase></svg></pf-icon-tile>
        } @else {
          <pf-icon-tile icon tone="funding"><svg lucideSearch></svg></pf-icon-tile>
        }
      </pf-card-header>
      <ul class="divide-y divide-line">
        @for (m of memberships(); track m.campaign_id) {
          <li>
            <a
              [routerLink]="role() === 'student' ? '/student/c/' + m.campaign_id + '/room' : '/investor/c/' + m.campaign_id + '/browse'"
              class="group flex items-center gap-3 px-4 py-3 no-underline hover:bg-surface-2 hover:no-underline sm:px-5"
            >
              <span class="min-w-0 flex-1">
                <span class="block truncate text-[14px] font-semibold text-fg">{{ m.title }}</span>
                @if (role() === 'student') {
                  <span class="block truncate text-[12.5px] text-fg-muted">{{ m.team_name ? 'Your team: ' + m.team_name : 'You are not in a team here.' }}</span>
                } @else if (m.owner_name) {
                  <span class="block truncate text-[12.5px] text-fg-muted">Lecturer: {{ m.owner_name }}</span>
                }
              </span>
              <pf-status-badge [status]="m.status" />
              <svg lucideChevronRight class="size-4 shrink-0 text-fg-subtle group-hover:text-fg-muted" aria-hidden="true"></svg>
            </a>
          </li>
        }
      </ul>
    </pf-card>
  `,
})
export class CampaignList {
  readonly memberships = input.required<Membership[]>();
  readonly role = input<ParticipantRole>('student');
}

/* ----------------------------------------------------------------------------- student home */

/**
 * /student: the campaign picker and the join form. With exactly one campaign where the
 * student is in a team, it opens that room directly, unless the URL asks for the picker
 * (?pick=1) or the join form (?join=1).
 */
@Component({
  selector: 'pf-student-home-page',
  imports: [Skeleton, PageHeader, JoinCard, CampaignList],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (!me() || target()) {
      <div class="mx-auto max-w-[520px] space-y-4 pt-10">
        <pf-skeleton class="h-8 w-48" />
        <pf-skeleton class="h-40" />
      </div>
    } @else if (memberships().length === 0) {
      <div class="mx-auto max-w-[560px]">
        <pf-page-header [title]="'Welcome, ' + firstName()" description="You are not in a team yet. Join one to see your pitch room." />
        <pf-join-card title="Join your team" [autofocus]="true" [emailVerified]="!!me()!.user.email_verified" [emailService]="!!me()!.email_service" />
      </div>
    } @else if (joinFirst()) {
      <div class="mx-auto max-w-[560px] space-y-5">
        <pf-page-header title="Join a team" description="Enter the join code of the team you want to join." class="!mb-0" />
        <pf-join-card title="Join a team" [autofocus]="true" [emailVerified]="!!me()!.user.email_verified" [emailService]="!!me()!.email_service" />
        <pf-campaign-list [memberships]="memberships()" />
      </div>
    } @else {
      <div class="mx-auto max-w-[560px] space-y-5">
        <pf-page-header
          [title]="'Welcome, ' + firstName()"
          description="Open a campaign to go to its project room. To join another team, enter its join code below."
          class="!mb-0"
        />
        <pf-campaign-list [memberships]="memberships()" />
        <pf-join-card title="Join a team" [emailVerified]="!!me()!.user.email_verified" [emailService]="!!me()!.email_service" />
      </div>
    }
  `,
})
export class StudentHomePage {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  /** ?join=1 and ?pick=1, bound by the router. */
  readonly join = input<string | undefined>();
  readonly pick = input<string | undefined>();
  protected readonly me = this.auth.me.data;
  protected readonly joinFirst = computed(() => this.join() === '1');
  protected readonly firstName = computed(() => this.me()?.user.full_name.split(' ')[0] ?? '');
  protected readonly memberships = computed(() => sorted(this.me()?.memberships ?? []));
  protected readonly target = computed(() => {
    const usable = (this.me()?.memberships ?? []).filter((m) => m.status !== 'archived' && !!m.team_id);
    return usable.length === 1 && !this.joinFirst() && this.pick() !== '1' ? usable[0].campaign_id : null;
  });

  constructor() {
    injectCrumbs(() => [{ label: this.memberships().length === 0 ? 'Join your team' : this.joinFirst() ? 'Join a team' : 'My campaigns' }]);
    effect(() => {
      const t = this.target();
      if (t) void this.router.navigateByUrl(`/student/c/${t}/room`, { replaceUrl: true });
    });
  }
}

/* ----------------------------------------------------------------------------- investor home */

/**
 * /investor: the campaign picker. With exactly one campaign that is not archived it opens
 * that campaign directly, unless the URL asks for the picker (?pick=1).
 */
@Component({
  selector: 'pf-investor-home-page',
  imports: [RouterLink, Button, Card, EmptyState, Skeleton, PageHeader, CampaignList],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (!me() || target()) {
      <div class="space-y-4">
        <pf-skeleton class="h-8 w-48" />
        <pf-skeleton class="h-48" />
      </div>
    } @else if (memberships().length === 0) {
      <pf-page-header [title]="'Welcome, ' + firstName()" description="Investors back student pitches with virtual dollars. No real money is involved." />
      <pf-card>
        <pf-empty-state [icon]="mailIcon" title="No campaign invitation yet">
          A lecturer invites you to each campaign by email. When you accept, the campaign appears here and you can browse pitches and place your
          investments. Ask the lecturer to send a new invitation if you cannot find yours.
          <a action pfButton variant="secondary" routerLink="/profile">Open your profile</a>
        </pf-empty-state>
      </pf-card>
    } @else {
      <pf-page-header
        [title]="'Welcome, ' + firstName()"
        description="Choose a campaign to browse its pitches. You invest virtual dollars. No real money is involved."
      />
      <pf-campaign-list class="max-w-[720px]" [memberships]="memberships()" role="investor" />
    }
  `,
})
export class InvestorHomePage {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  readonly pick = input<string | undefined>();
  protected readonly mailIcon = LucideMailOpen;
  protected readonly me = this.auth.me.data;
  protected readonly firstName = computed(() => this.me()?.user.full_name.split(' ')[0] ?? '');
  protected readonly memberships = computed(() => sorted(this.me()?.memberships ?? []));
  protected readonly target = computed(() => {
    const live = (this.me()?.memberships ?? []).filter((m) => m.status !== 'archived');
    return live.length === 1 && this.pick() !== '1' ? live[0].campaign_id : null;
  });

  constructor() {
    injectCrumbs(() => [{ label: this.memberships().length === 0 ? 'Invitations' : 'My campaigns' }]);
    effect(() => {
      const t = this.target();
      if (t) void this.router.navigateByUrl(`/investor/c/${t}/browse`, { replaceUrl: true });
    });
  }
}

/* ----------------------------------------------------------------------------- browse */

@Component({
  selector: 'pf-browse-page',
  imports: [StatusBadge, PageHeader, PitchGrid],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-page-header
      title="Browse teams"
      [description]="
        role() === 'student'
          ? 'Read the pitches and back the teams you believe in. You cannot back your own team.'
          : 'Read the pitches and put your virtual dollars into the teams you believe in.'
      "
    >
      @if (campaign.data(); as c) {
        <pf-status-badge eyebrow [status]="c.status" />
      }
    </pf-page-header>
    <pf-pitch-grid [cid]="cid()" [role]="role()" />
  `,
})
export class BrowsePage {
  readonly cid = input.required<string>();
  readonly role = input.required<ParticipantRole>();
  protected readonly campaign = injectParticipantCampaign(this.cid);

  constructor() {
    injectCrumbs(() => [{ label: this.campaign.data()?.title ?? 'Campaign' }, { label: 'Browse teams' }]);
  }
}

