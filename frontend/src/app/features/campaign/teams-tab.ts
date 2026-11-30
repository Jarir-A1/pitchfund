import { CdkMenuTrigger } from '@angular/cdk/menu';
import { ChangeDetectionStrategy, Component, computed, effect, inject, input, model, output, signal, untracked } from '@angular/core';
import { injectMutation } from '@tanstack/angular-query';
import { LucideEllipsis, LucideKeyRound, LucidePencil, LucidePlus, LucideTrash2, LucideUserPlus, LucideUsers } from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../core/api';
import type { components } from '../../core/api-types';
import { money } from '../../core/format';
import { injectRefreshCampaign, injectTeams, type CampaignDetail, type TeamRow } from '../../core/queries/campaign';
import { ToastService } from '../../core/toast';
import { pluralize } from '../../core/utils';
import { Badge, type BadgeTone } from '../../ui/badge';
import { Button, IconButton } from '../../ui/button';
import { Card, CardHeader } from '../../ui/card';
import { TABLE } from '../../ui/data';
import { ConfirmService, Dialog } from '../../ui/dialog';
import { EmptyState, Notice } from '../../ui/feedback';
import { Autofocus, Field, Input } from '../../ui/field';
import { TeamMark } from '../../ui/identity';
import { MENU, MENU_ALIGN_END } from '../../ui/menu';
import { CopyChip, PanelSkeleton, QueryError } from './common';
import { EmailChips, isEmail } from './email-chips';
import { InviteLinksDialog, type Invite } from './invite-links';

type TeamFormResult = components['schemas']['TeamFormResult'];
type MemberResult = components['schemas']['MemberResult'];
type RemoveResult = components['schemas']['TeamRemoveResult'];
type FormErrors = { name?: string; idea?: string; emails?: string; form?: string };

/* ----------------------------------------------------------------------------- dialogs */

@Component({
  selector: 'pf-form-team-dialog',
  imports: [Dialog, Button, Field, Input, Autofocus, Notice, EmailChips],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-dialog
      [(open)]="open"
      [dismissible]="!m.isPending()"
      title="Form a team"
      description="Members who have no account yet receive an invitation. Everyone gets a wallet."
      size="md"
      form
      (submitted)="submit()"
    >
      <div class="space-y-4">
        <pf-field label="Team name" required [error]="errors().name" htmlFor="ft-name">
          <input pfInput id="ft-name" pfAutofocus [value]="name()" (input)="name.set($any($event.target).value)" [invalid]="!!errors().name" autocomplete="off" />
        </pf-field>
        <pf-field label="Idea in one line" [hint]="idea().length + '/160. Shown on the team\\'s pitch card.'" [error]="errors().idea" htmlFor="ft-idea">
          <input pfInput id="ft-idea" [value]="idea()" (input)="idea.set($any($event.target).value)" [invalid]="!!errors().idea" maxlength="170" autocomplete="off" />
        </pf-field>
        <pf-email-chips label="Member emails" [value]="emails()" (valueChange)="emails.set($event); clearEmails()" [error]="errors().emails" markLead />
        @if (errors().form) {
          <pf-notice tone="danger">{{ errors().form }}</pf-notice>
        }
      </div>
      <ng-container footer>
        <button pfButton type="button" variant="ghost" (click)="open.set(false)" [disabled]="m.isPending()">Cancel</button>
        <button pfButton type="submit" [loading]="m.isPending()">Form team</button>
      </ng-container>
    </pf-dialog>
  `,
})
export class FormTeamDialog {
  private readonly api = inject(Api);
  readonly campaignId = input.required<string>();
  readonly open = model(false);
  readonly done = output<TeamFormResult>();
  protected readonly name = signal('');
  protected readonly idea = signal('');
  protected readonly emails = signal<string[]>([]);
  protected readonly errors = signal<FormErrors>({});

  protected readonly m = injectMutation(() => ({
    mutationFn: () =>
      this.api.post<TeamFormResult>(`/campaigns/${this.campaignId()}/teams`, {
        name: this.name().trim(),
        idea: this.idea().trim(),
        member_emails: this.emails(),
      }),
    onSuccess: (res: TeamFormResult) => {
      this.name.set('');
      this.idea.set('');
      this.emails.set([]);
      this.errors.set({});
      this.done.emit(res);
    },
    onError: (err: Error) => {
      if (err instanceof ApiError && err.field === 'name') this.errors.set({ name: err.message });
      else if (err instanceof ApiError && err.field === 'idea') this.errors.set({ idea: err.message });
      else if (err instanceof ApiError && (err.field?.startsWith('member_emails') || err.field === 'email')) this.errors.set({ emails: err.message });
      else this.errors.set({ form: errorMessage(err) });
    },
  }));

  protected clearEmails(): void {
    this.errors.update((p) => ({ ...p, emails: undefined }));
  }

  protected submit(): void {
    const e: FormErrors = {};
    if (!this.name().trim()) e.name = 'Give the team a name.';
    if (this.idea().length > 160) e.idea = 'Keep the idea to 160 characters.';
    if (this.emails().length === 0) e.emails = 'Add at least one member email.';
    else if (this.emails().some((x) => !isEmail(x))) e.emails = 'One of the emails is not valid. Remove it or fix it.';
    this.errors.set(e);
    if (Object.keys(e).length === 0) this.m.mutate();
  }
}

@Component({
  selector: 'pf-rename-team-dialog',
  imports: [Dialog, Button, Field, Input, Autofocus],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-dialog [open]="!!team()" (openChange)="!$event && closed.emit()" title="Rename team" size="sm" form (submitted)="submit()">
      <pf-field label="Team name" [error]="error()" htmlFor="rn-name">
        <input pfInput id="rn-name" pfAutofocus [value]="name()" (input)="name.set($any($event.target).value)" [invalid]="!!error()" autocomplete="off" />
      </pf-field>
      <ng-container footer>
        <button pfButton type="button" variant="ghost" (click)="closed.emit()">Cancel</button>
        <button pfButton type="submit" [loading]="m.isPending()">Save name</button>
      </ng-container>
    </pf-dialog>
  `,
})
export class RenameTeamDialog {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  readonly team = input<TeamRow | null>(null);
  readonly closed = output<void>();
  readonly done = output<void>();
  protected readonly name = signal('');
  protected readonly error = signal<string | null>(null);

  constructor() {
    // A new team to rename: start from its current name.
    effect(() => {
      const t = this.team();
      untracked(() => {
        if (t) {
          this.name.set(t.name);
          this.error.set(null);
        }
      });
    });
  }

  protected readonly m = injectMutation(() => ({
    mutationFn: () => this.api.patch(`/teams/${this.team()!.id}`, { name: this.name().trim() }),
    onSuccess: () => {
      this.toast.success('Team renamed.');
      this.done.emit();
    },
    onError: (e: Error) => this.error.set(errorMessage(e)),
  }));

  protected submit(): void {
    if (this.name().trim()) this.m.mutate();
    else this.error.set('Give the team a name.');
  }
}

@Component({
  selector: 'pf-members-dialog',
  imports: [Dialog, Button, Field, Input, Badge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-dialog [open]="!!team()" (openChange)="!$event && closed.emit()" [title]="team() ? 'Members of ' + team()!.name : 'Members'" size="md">
      @if (team(); as t) {
        <div class="space-y-5">
          <ul class="divide-y divide-line rounded-[var(--r)] border border-line">
            @for (m of t.members; track m.user_id) {
              <li class="flex items-center justify-between gap-3 px-3 py-2.5">
                <div class="min-w-0">
                  <div class="flex items-center gap-2 text-[13.5px] font-medium">
                    <span class="truncate">{{ m.full_name }}</span>
                    @if (m.role_in_team === 'lead') {
                      <pf-badge tone="primary">Lead</pf-badge>
                    }
                    @if (!m.activated) {
                      <pf-badge tone="warning">Invited</pf-badge>
                    }
                  </div>
                  <div class="truncate text-[12.5px] text-fg-muted">{{ m.email }}</div>
                </div>
                <button pfButton size="sm" variant="ghost" (click)="askDrop(m.user_id, m.full_name)" [disabled]="t.members.length <= 1 || drop.isPending()">Remove</button>
              </li>
            }
          </ul>
          <form (submit)="$event.preventDefault(); submitAdd()" novalidate class="space-y-2">
            <pf-field label="Add a member" [error]="error()" htmlFor="am-email">
              <div class="flex gap-2">
                <input
                  pfInput
                  id="am-email"
                  type="email"
                  [value]="email()"
                  (input)="email.set($any($event.target).value); error.set(null)"
                  [invalid]="!!error()"
                  placeholder="name@university.edu"
                  autocomplete="off"
                />
                <button pfButton type="submit" variant="secondary" [loading]="add.isPending()">Add</button>
              </div>
            </pf-field>
          </form>
        </div>
      }
      <ng-container footer><button pfButton (click)="closed.emit()">Done</button></ng-container>
    </pf-dialog>
  `,
})
export class MembersDialog {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  readonly team = input<TeamRow | null>(null);
  readonly closed = output<void>();
  readonly changed = output<Invite | null>();
  protected readonly email = signal('');
  protected readonly error = signal<string | null>(null);

  protected readonly add = injectMutation(() => ({
    mutationFn: () => this.api.post<MemberResult>(`/teams/${this.team()!.id}/members`, { email: this.email().trim().toLowerCase() }),
    onSuccess: (r: MemberResult) => {
      this.email.set('');
      this.error.set(null);
      this.toast.success('Member added.');
      this.changed.emit(r.invite ?? null);
    },
    onError: (e: Error) => this.error.set(errorMessage(e)),
  }));

  protected readonly drop = injectMutation(() => ({
    mutationFn: (userId: string) => this.api.delete<MemberResult>(`/teams/${this.team()!.id}/members/${userId}`),
    onSuccess: () => {
      this.toast.success('Member removed.');
      this.changed.emit(null);
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected submitAdd(): void {
    if (!isEmail(this.email().trim())) {
      this.error.set('Enter a valid email address.');
      return;
    }
    this.add.mutate();
  }

  protected async askDrop(userId: string, name: string): Promise<void> {
    const { confirmed } = await this.confirm.ask({
      title: `Remove ${name}?`,
      message: "They lose access to this team's room. Their wallet stays, and any money they invested stays where it is.",
      confirmLabel: 'Remove member',
      tone: 'danger',
    });
    if (confirmed) this.drop.mutate(userId);
  }
}

/* ----------------------------------------------------------------------------- tab */

@Component({
  selector: 'pf-submission-chips',
  imports: [Badge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @if (s(); as s) {
      <div class="flex flex-wrap gap-1">
        <pf-badge [tone]="proposalTone()" [attr.title]="s.proposal_filename">{{ proposalText() }}</pf-badge>
        <pf-badge [tone]="s.slides ? 'success' : 'neutral'">{{ s.slides ? 'Slides' : 'No slides' }}</pf-badge>
        <pf-badge [tone]="s.video ? 'success' : 'neutral'">{{ s.video ? 'Video' : 'No video' }}</pf-badge>
        <span class="num w-full text-[12px] text-fg-subtle">Version {{ s.version_no }}</span>
      </div>
    } @else {
      <pf-badge>Nothing uploaded</pf-badge>
    }
  `,
})
export class SubmissionChips {
  readonly s = input<TeamRow['submission']>();
  protected readonly proposalTone = computed<BadgeTone>(() => {
    const s = this.s();
    if (!s) return 'neutral';
    return s.proposal_status === 'ready' ? 'success' : s.proposal_status === 'failed' ? 'danger' : s.proposal ? 'warning' : 'neutral';
  });
  protected readonly proposalText = computed(() => {
    const s = this.s();
    if (!s?.proposal) return 'No proposal';
    return s.proposal_status === 'ready' ? 'Proposal ready' : s.proposal_status === 'failed' ? 'Proposal failed' : 'Proposal processing';
  });
}

@Component({
  selector: 'pf-teams-tab',
  imports: [
    CdkMenuTrigger,
    ...MENU,
    LucideEllipsis,
    LucideKeyRound,
    LucidePencil,
    LucidePlus,
    LucideTrash2,
    LucideUserPlus,
    LucideUsers,
    Badge,
    Button,
    IconButton,
    Card,
    CardHeader,
    ...TABLE,
    EmptyState,
    Notice,
    TeamMark,
    CopyChip,
    PanelSkeleton,
    QueryError,
    SubmissionChips,
    FormTeamDialog,
    RenameTeamDialog,
    MembersDialog,
    InviteLinksDialog,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (q.isPending()) {
      <pf-panel-skeleton />
    } @else if (q.isError()) {
      <pf-query-error [error]="q.error()" (retry)="q.refetch()" />
    } @else if (q.data(); as data) {
      <div class="space-y-4">
        @if (!data.can_edit) {
          <pf-notice tone="info" title="Teams are fixed now">Teams can only be changed while the campaign is a draft, open or in funding.</pf-notice>
        }
        <pf-card>
          <pf-card-header
            title="Teams"
            [description]="data.teams.length + ' ' + (data.teams.length === 1 ? 'team' : 'teams') + '. Each member gets a wallet and a private project room.'"
          >
            <svg icon lucideUsers class="size-4 text-fg-subtle" aria-hidden="true"></svg>
            <button actions pfButton size="sm" (click)="forming.set(true)" [disabled]="!data.can_edit"><svg lucidePlus></svg>Form team</button>
          </pf-card-header>
          @if (data.teams.length === 0) {
            <pf-empty-state compact [icon]="usersIcon" title="No teams yet">
              Teams are made from student emails. Students who have no account get an invitation.
              @if (data.can_edit) {
                <button action pfButton size="sm" (click)="forming.set(true)"><svg lucidePlus></svg>Form your first team</button>
              }
            </pf-empty-state>
          } @else {
            <div pfTableWrap>
              <table pfTable>
                <thead>
                  <tr>
                    <th pfTh>Team</th>
                    <th pfTh>Members</th>
                    <th pfTh>Join code</th>
                    <th pfTh>Submission</th>
                    <th pfTh numeric>Backed</th>
                    <th pfTh><span class="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  @for (t of data.teams; track t.id) {
                    <tr pfTr>
                      <td pfTd>
                        <div class="flex items-center gap-2.5">
                          <pf-team-mark [name]="t.name" [code]="t.code" [colorIndex]="t.color_index" size="sm" />
                          <div class="min-w-0">
                            <div class="font-medium">{{ t.name }} <span class="font-normal text-fg-subtle">{{ t.code }}</span></div>
                            @if (t.idea) {
                              <div class="max-w-[220px] truncate text-[12.5px] text-fg-muted">{{ t.idea }}</div>
                            }
                          </div>
                        </div>
                      </td>
                      <td pfTd>
                        <ul class="space-y-1">
                          @for (m of t.members; track m.user_id) {
                            <li class="flex items-center gap-2 whitespace-nowrap text-[13px]">
                              <span [title]="m.email">{{ m.full_name }}</span>
                              @if (m.role_in_team === 'lead') {
                                <pf-badge tone="primary">Lead</pf-badge>
                              }
                              @if (m.activated) {
                                <pf-badge tone="success">Active</pf-badge>
                              } @else {
                                <pf-badge tone="warning" title="They have not set a password yet.">Invited</pf-badge>
                              }
                            </li>
                          }
                        </ul>
                      </td>
                      <td pfTd><pf-copy-chip [value]="t.join_code" label="join code" /></td>
                      <td pfTd><pf-submission-chips [s]="t.submission" /></td>
                      <td pfTd numeric>
                        <div class="font-medium text-funding">{{ money(t.funding.total ?? 0) }}</div>
                        <div class="text-[12px] font-normal text-fg-subtle">{{ pluralize(t.funding.backers ?? 0, 'backer') }}</div>
                      </td>
                      <td pfTd class="w-10 text-right">
                        <button pfIconButton [label]="'Actions for ' + t.name" size="sm" [cdkMenuTriggerFor]="menu" [cdkMenuPosition]="alignEnd">
                          <svg lucideEllipsis></svg>
                        </button>
                        <ng-template #menu>
                          <pf-menu>
                            <button pfMenuItem [disabled]="!data.can_edit" (triggered)="managing.set(t.id)"><svg lucideUserPlus></svg>Manage members</button>
                            <button pfMenuItem [disabled]="!data.can_edit" (triggered)="renaming.set(t)"><svg lucidePencil></svg>Rename team</button>
                            <button pfMenuItem [disabled]="!data.can_edit" (triggered)="askRegenerate(t)"><svg lucideKeyRound></svg>Replace join code</button>
                            <pf-menu-separator />
                            <button pfMenuItem danger [disabled]="!data.can_edit" (triggered)="askRemove(t)"><svg lucideTrash2></svg>Remove team</button>
                          </pf-menu>
                        </ng-template>
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          }
        </pf-card>
      </div>
    }

    <pf-form-team-dialog [campaignId]="campaign().id" [(open)]="forming" (done)="onFormed($event)" />
    <pf-rename-team-dialog [team]="renaming()" (closed)="renaming.set(null)" (done)="renaming.set(null); refresh()" />
    <pf-members-dialog [team]="managingTeam()" (closed)="managing.set(null)" (changed)="onMembersChanged($event)" />
    <pf-invite-links-dialog [invites]="invites()" (closed)="invites.set([])" />
  `,
})
export class TeamsTab {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  readonly campaign = input.required<CampaignDetail>();
  protected readonly money = money;
  protected readonly pluralize = pluralize;
  protected readonly usersIcon = LucideUsers;
  protected readonly alignEnd = MENU_ALIGN_END;

  protected readonly q = injectTeams(() => this.campaign().id);
  // Teams feed the readiness checks, so refresh the whole campaign (detail, overview, teams and integrity).
  protected readonly refresh = injectRefreshCampaign(() => this.campaign().id);
  protected readonly forming = signal(false);
  protected readonly invites = signal<Invite[]>([]);
  protected readonly renaming = signal<TeamRow | null>(null);
  protected readonly managing = signal<string | null>(null);
  protected readonly managingTeam = computed(() => this.q.data()?.teams.find((t) => t.id === this.managing()) ?? null);

  protected readonly regenerate = injectMutation(() => ({
    mutationFn: (teamId: string) => this.api.post<{ join_code: string }>(`/teams/${teamId}/join-code/regenerate`),
    onSuccess: async () => {
      await this.refresh();
      this.toast.success('A new join code is ready. The old one no longer works.');
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected readonly remove = injectMutation(() => ({
    mutationFn: (teamId: string) => this.api.delete<RemoveResult>(`/teams/${teamId}`),
    onSuccess: async (r: RemoveResult) => {
      await this.refresh();
      this.toast.success(
        r.refunded_investments
          ? `${r.name} removed. ${r.refunded_investments} ${r.refunded_investments === 1 ? 'investment' : 'investments'} (${money(r.refunded_amount)}) went back to the backers.`
          : `${r.name} removed.`,
        { description: 'A removed team cannot be restored. Form it again if this was a mistake.' },
      );
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected onFormed(res: TeamFormResult): void {
    this.forming.set(false);
    void this.refresh();
    this.toast.success(`${res.team.name} formed with ${res.team.members.length} ${res.team.members.length === 1 ? 'member' : 'members'}.`);
    if (res.invites.some((i) => i.needs_activation)) this.invites.set(res.invites);
  }

  protected onMembersChanged(invite: Invite | null): void {
    void this.refresh();
    if (invite?.needs_activation) this.invites.set([invite]);
  }

  protected async askRemove(t: TeamRow): Promise<void> {
    const n = t.members.length;
    const { confirmed } = await this.confirm.ask({
      title: `Remove ${t.name}?`,
      message: [
        `The team leaves the campaign and its ${n} ${n === 1 ? 'member' : 'members'} lose access to the room.` +
          (t.funding.investments > 0
            ? ` ${t.funding.investments} ${t.funding.investments === 1 ? 'investment' : 'investments'} worth ${money(t.funding.total ?? 0)} will be refunded to the backers' wallets.`
            : ' It has no investments, so nothing is refunded.'),
        'This is saved in the audit trail and cannot be undone.',
      ],
      confirmLabel: 'Remove team',
      tone: 'danger',
    });
    if (confirmed) this.remove.mutate(t.id);
  }

  protected async askRegenerate(t: TeamRow): Promise<void> {
    const { confirmed } = await this.confirm.ask({
      title: 'Replace the join code?',
      message: `Students who have not joined ${t.name} yet will need the new code. The old code stops working.`,
      confirmLabel: 'Replace code',
    });
    if (confirmed) this.regenerate.mutate(t.id);
  }
}
