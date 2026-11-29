import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, model, output, signal, untracked } from '@angular/core';
import { QueryClient, injectMutation, injectQuery, keepPreviousData } from '@tanstack/angular-query';
import { LucideLock, LucideMailPlus, LucideSearch, LucideSend, LucideUserCheck, LucideUserPlus, LucideUserX } from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../core/api';
import type { components } from '../../core/api-types';
import { date, num, relative } from '../../core/format';
import { accountKeys, type Lecturer, type LecturerList } from '../../core/queries/account';
import { ToastService } from '../../core/toast';
import { DevLink } from '../../features/account/dev-link';
import { injectCrumbs } from '../../shell/shell-state';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { Stat, StatRow, TABLE } from '../../ui/data';
import { ConfirmService, Dialog } from '../../ui/dialog';
import { EmptyState, Notice, Skeleton } from '../../ui/feedback';
import { Autofocus, Field, Input, InputGroup, Segmented } from '../../ui/field';
import { Avatar } from '../../ui/identity';
import { PageHeader } from '../../ui/page';

type ActionOut = components['schemas']['LecturerActionOut'];
type InviteOut = components['schemas']['LecturerInviteOut'];
type Filter = 'all' | 'active' | 'invited' | 'deactivated';
type AddErrors = { full_name?: string; email?: string; form?: string };

@Component({
  selector: 'pf-add-lecturer-dialog',
  imports: [Dialog, DevLink, Notice, Field, Input, Autofocus, Button, LucideMailPlus],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-dialog
      [open]="open()"
      (openChange)="onOpenChange($event)"
      [title]="result() ? 'Invitation created' : 'Add a lecturer'"
      [description]="result() ? null : 'They will get a link to set their name and password.'"
      size="sm"
      [form]="!result()"
      (submitted)="submit()"
    >
      @if (result(); as r) {
        <div class="space-y-3">
          <pf-notice tone="success">{{ r.lecturer.full_name }} ({{ r.lecturer.email }}) can now activate their account from the invitation.</pf-notice>
          @if (r.invite.dev_link) {
            <pf-dev-link [link]="r.invite.dev_link" />
          }
        </div>
      } @else {
        <div class="space-y-4">
          @if (errors().form) {
            <pf-notice tone="danger">{{ errors().form }}</pf-notice>
          }
          <pf-field label="Full name" htmlFor="lec-name" [error]="errors().full_name" required>
            <input pfInput id="lec-name" pfAutofocus [value]="name()" [invalid]="!!errors().full_name" (input)="name.set($any($event.target).value); clear('full_name')" />
          </pf-field>
          <pf-field label="Email" htmlFor="lec-email" [error]="errors().email" required>
            <input pfInput id="lec-email" type="email" [value]="email()" [invalid]="!!errors().email" (input)="email.set($any($event.target).value); clear('email')" />
          </pf-field>
          <pf-field label="Department" htmlFor="lec-dept" hint="Optional.">
            <input pfInput id="lec-dept" [value]="dept()" (input)="dept.set($any($event.target).value)" />
          </pf-field>
        </div>
      }
      <ng-container footer>
        @if (result()) {
          <button pfButton (click)="open.set(false)">Done</button>
        } @else {
          <button pfButton type="button" variant="secondary" (click)="open.set(false)">Cancel</button>
          <button pfButton type="submit" [loading]="invite.isPending()"><svg lucideMailPlus></svg>Send invitation</button>
        }
      </ng-container>
    </pf-dialog>
  `,
})
export class AddLecturerDialog {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  readonly open = model(false);
  readonly done = output<void>();
  protected readonly name = signal('');
  protected readonly email = signal('');
  protected readonly dept = signal('');
  protected readonly errors = signal<AddErrors>({});
  protected readonly result = signal<InviteOut | null>(null);

  protected readonly invite = injectMutation(() => ({
    mutationFn: () =>
      this.api.post<InviteOut>('/admin/lecturers', {
        full_name: this.name().trim(),
        email: this.email().trim(),
        department: this.dept().trim() || null,
      }),
    onSuccess: (r: InviteOut) => {
      this.result.set(r);
      this.toast.success(`${r.lecturer.full_name} was invited.`);
      this.done.emit();
    },
    onError: (err: Error) => {
      if (err instanceof ApiError && (err.field === 'full_name' || err.field === 'email')) this.errors.set({ [err.field]: err.message });
      else this.errors.set({ form: errorMessage(err) });
    },
  }));

  /** The clean-up planned for after the closing animation, if it has not run yet. */
  private resetTimer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    // However it closes (Done, Cancel, Escape, the X), the next opening starts with an empty form.
    // The form is cleared shortly AFTER closing, so the old content does not flash while the dialog
    // fades out. If it opens again before that clean-up ran, the clean-up happens at once instead:
    // a late one would wipe what the admin is already typing.
    effect(() => {
      const isOpen = this.open();
      untracked(() => {
        if (this.resetTimer !== undefined) {
          clearTimeout(this.resetTimer);
          this.resetTimer = undefined;
          if (isOpen) this.reset();
        }
        if (!isOpen) {
          this.resetTimer = setTimeout(() => {
            this.resetTimer = undefined;
            this.reset();
          }, 200);
        }
      });
    });
    inject(DestroyRef).onDestroy(() => clearTimeout(this.resetTimer));
  }

  protected onOpenChange(o: boolean): void {
    this.open.set(o);
  }

  private reset(): void {
    this.name.set('');
    this.email.set('');
    this.dept.set('');
    this.errors.set({});
    this.result.set(null);
  }

  protected clear(field: 'full_name' | 'email'): void {
    this.errors.update((x) => ({ ...x, [field]: undefined }));
  }

  protected submit(): void {
    if (this.result()) return;
    const next: AddErrors = {};
    if (!this.name().trim()) next.full_name = "Enter the lecturer's full name.";
    const email = this.email().trim();
    if (!email) next.email = 'Enter an email address.';
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) next.email = 'That is not a valid email address.';
    this.errors.set(next);
    if (Object.keys(next).length === 0) this.invite.mutate();
  }
}

@Component({
  selector: 'pf-admin-page',
  imports: [
    LucideSearch,
    LucideSend,
    LucideUserCheck,
    LucideUserPlus,
    LucideUserX,
    DevLink,
    Badge,
    Button,
    Card,
    CardBody,
    CardHeader,
    Stat,
    StatRow,
    ...TABLE,
    Dialog,
    EmptyState,
    Notice,
    Skeleton,
    Input,
    InputGroup,
    Segmented,
    Avatar,
    PageHeader,
    AddLecturerDialog,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-page-header
      title="Lecturer accounts"
      description="Invite lecturers, and switch accounts off when someone leaves. Lecturers create and run their own campaigns."
    >
      <button actions pfButton (click)="addOpen.set(true)"><svg lucideUserPlus></svg>Add lecturer</button>
    </pf-page-header>

    <pf-card class="mb-5">
      <pf-card-body>
        @if (list.data()?.totals; as totals) {
          <pf-stat-row>
            <pf-stat label="Lecturers" [value]="num(totals.lecturers)" />
            <pf-stat label="Active" [value]="num(totals.active)" tone="funding" />
            <pf-stat label="Invited" [value]="num(totals.invited)" />
            <pf-stat label="Deactivated" [value]="num(totals.deactivated)" />
            <pf-stat label="Campaigns" [value]="num(totals.campaigns)" />
            <pf-stat label="Live now" [value]="num(totals.live_campaigns)" tone="primary" />
          </pf-stat-row>
        } @else {
          <pf-skeleton class="h-12" />
        }
      </pf-card-body>
    </pf-card>

    <pf-card>
      <pf-card-header title="Accounts">
        <pf-segmented actions label="Show accounts" size="sm" [(value)]="filter" [options]="filterOptions" />
      </pf-card-header>
      <div class="border-b border-line px-4 py-3 sm:px-5">
        <label class="sr-only" for="lecturer-search">Search lecturers</label>
        <pf-input-group class="sm:max-w-[320px]">
          <svg leading lucideSearch></svg>
          <input pfInput id="lecturer-search" type="search" placeholder="Search by name or email" [value]="search()" (input)="search.set($any($event.target).value)" />
        </pf-input-group>
      </div>

      @if (list.isPending()) {
        <pf-card-body class="space-y-3">
          @for (i of [0, 1, 2, 3]; track i) {
            <pf-skeleton class="h-12" />
          }
        </pf-card-body>
      } @else if (list.isError()) {
        <pf-card-body>
          <pf-notice tone="danger" title="Could not load the lecturer list.">
            {{ listError() }}
            <button action pfButton size="sm" variant="secondary" (click)="list.refetch()">Try again</button>
          </pf-notice>
        </pf-card-body>
      } @else if (rows().length === 0) {
        <pf-empty-state [icon]="userPlusIcon" [title]="q() || filter() !== 'all' ? 'No lecturers match' : 'No lecturers yet'">
          {{ q() || filter() !== 'all' ? 'Try another filter or search.' : 'Invite the first lecturer. They get a link to set their own password.' }}
          @if (!q() && filter() === 'all') {
            <button action pfButton (click)="addOpen.set(true)"><svg lucideUserPlus></svg>Add lecturer</button>
          }
        </pf-empty-state>
      } @else {
        <div pfTableWrap>
          <table pfTable>
            <thead>
              <tr>
                <th pfTh>Lecturer</th>
                <th pfTh>Status</th>
                <th pfTh numeric>Campaigns</th>
                <th pfTh numeric>Live</th>
                <th pfTh>Last sign-in</th>
                <th pfTh class="text-right">Actions</th>
              </tr>
            </thead>
            <tbody>
              @for (l of rows(); track l.id) {
                <tr pfTr>
                  <td pfTd>
                    <div class="flex items-center gap-3">
                      <pf-avatar [name]="l.full_name" size="sm" />
                      <div class="min-w-0">
                        <div class="truncate font-medium">{{ l.full_name }}</div>
                        <div class="truncate text-[12.5px] text-fg-muted">{{ l.email }}{{ l.department ? ' · ' + l.department : '' }}</div>
                      </div>
                    </div>
                  </td>
                  <td pfTd>
                    @if (l.status === 'active') {
                      <pf-badge tone="success" dot>Active</pf-badge>
                    } @else if (l.status === 'invited') {
                      @if (l.invite_expired) {
                        <pf-badge tone="warning" dot title="The invitation link has expired. Send a new one.">Invite expired</pf-badge>
                      } @else {
                        <pf-badge tone="info" dot [attr.title]="l.invite_expires_at ? 'Link valid until ' + date(l.invite_expires_at) : null">Invited</pf-badge>
                      }
                    } @else {
                      <pf-badge tone="neutral" dot>Deactivated</pf-badge>
                    }
                  </td>
                  <td pfTd numeric>{{ num(l.campaigns) }}</td>
                  <td pfTd numeric>
                    @if (l.live_campaigns > 0) {
                      <span class="font-medium text-funding">{{ num(l.live_campaigns) }}</span>
                    } @else {
                      0
                    }
                  </td>
                  <td pfTd class="whitespace-nowrap text-fg-muted">
                    @if (l.last_login_at) {
                      <span [title]="date(l.last_login_at)">{{ relative(l.last_login_at) }}</span>
                    } @else {
                      Never
                    }
                  </td>
                  <td pfTd>
                    <div class="flex justify-end gap-1.5">
                      @if (l.status === 'invited') {
                        <button pfButton size="sm" variant="secondary" [loading]="resend.isPending() && resend.variables()?.id === l.id" (click)="resend.mutate(l)">
                          <svg lucideSend></svg>Resend invite
                        </button>
                      }
                      @if (l.status === 'deactivated') {
                        <button pfButton size="sm" variant="secondary" [loading]="reactivate.isPending() && reactivate.variables() === l.id" (click)="reactivate.mutate(l.id)">
                          <svg lucideUserCheck></svg>Reactivate
                        </button>
                      } @else {
                        <button pfButton size="sm" variant="ghost" [disabled]="deactivate.isPending()" (click)="askDeactivate(l)"><svg lucideUserX></svg>Deactivate</button>
                      }
                    </div>
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }
    </pf-card>

    <pf-notice tone="neutral" [icon]="lockIcon" title="What an admin cannot reach" class="mt-5">
      Proposals, wallets and ledgers, rubric scores and results all live inside each lecturer's campaigns. This page only shows
      accounts and counts. Deactivating a lecturer never deletes or changes their campaigns.
    </pf-notice>

    <pf-add-lecturer-dialog [(open)]="addOpen" (done)="refresh()" />

    <pf-dialog
      [open]="!!linkFor()"
      (openChange)="!$event && linkFor.set(null)"
      title="Invitation link"
      [description]="linkFor() ? 'For ' + linkFor()!.email : null"
      size="sm"
    >
      @if (linkFor(); as l) {
        <pf-dev-link [link]="l.link" />
      }
      <ng-container footer><button pfButton (click)="linkFor.set(null)">Done</button></ng-container>
    </pf-dialog>
  `,
})
export class AdminPage {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);

  protected readonly num = num;
  protected readonly date = date;
  protected readonly relative = relative;
  protected readonly lockIcon = LucideLock;
  protected readonly userPlusIcon = LucideUserPlus;
  protected readonly filterOptions: { value: Filter; label: string }[] = [
    { value: 'all', label: 'All' },
    { value: 'active', label: 'Active' },
    { value: 'invited', label: 'Invited' },
    { value: 'deactivated', label: 'Deactivated' },
  ];

  protected readonly filter = signal<Filter>('all');
  protected readonly search = signal('');
  protected readonly q = signal('');
  protected readonly addOpen = signal(false);
  protected readonly linkFor = signal<{ email: string; link: string } | null>(null);

  protected readonly list = injectQuery(() => ({
    queryKey: accountKeys.lecturers(this.filter(), this.q()),
    queryFn: () =>
      this.api.get<LecturerList>('/admin/lecturers', { status: this.filter() === 'all' ? undefined : this.filter(), q: this.q() || undefined }),
    placeholderData: keepPreviousData,
  }));
  protected readonly rows = computed(() => this.list.data()?.lecturers ?? []);
  protected readonly listError = computed(() => errorMessage(this.list.error()));

  protected readonly reactivate = injectMutation(() => ({
    mutationFn: (id: string) => this.api.post<ActionOut>(`/admin/lecturers/${id}/reactivate`),
    onSuccess: (r: ActionOut) => {
      this.toast.success(r.message || `${r.lecturer.full_name} can sign in again.`);
      this.refresh();
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected readonly deactivate = injectMutation(() => ({
    mutationFn: ({ id, reason }: { id: string; reason?: string }) =>
      this.api.post<ActionOut>(`/admin/lecturers/${id}/deactivate`, { reason: reason ?? null }),
    onSuccess: (r: ActionOut) => {
      this.refresh();
      this.toast.success(`${r.lecturer.full_name} was deactivated.`, {
        description: r.sessions_revoked ? `Signed out of ${r.sessions_revoked} session${r.sessions_revoked === 1 ? '' : 's'}.` : undefined,
        duration: 8000,
        action: { label: 'Undo', onClick: () => this.reactivate.mutate(r.lecturer.id) },
      });
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected readonly resend = injectMutation(() => ({
    mutationFn: (l: Lecturer) => this.api.post<ActionOut>(`/admin/lecturers/${l.id}/resend-invite`).then((r) => ({ r, l })),
    onSuccess: ({ r, l }: { r: ActionOut; l: Lecturer }) => {
      this.toast.success(r.message || `A new invitation was sent to ${l.email}.`);
      if (r.invite?.dev_link) this.linkFor.set({ email: l.email, link: r.invite.dev_link });
      this.refresh();
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  constructor() {
    injectCrumbs(() => [{ label: 'Lecturers' }]);
    // Search after a short pause in typing.
    effect((onCleanup) => {
      const value = this.search().trim();
      const t = setTimeout(() => this.q.set(value), 250);
      onCleanup(() => clearTimeout(t));
    });
  }

  protected refresh(): void {
    void this.qc.invalidateQueries({ queryKey: accountKeys.lecturersAll });
  }

  protected async askDeactivate(l: Lecturer): Promise<void> {
    const res = await this.confirm.ask({
      title: `Deactivate ${l.full_name}?`,
      message: `They will be signed out everywhere and cannot sign in. Their ${l.campaigns} campaign${l.campaigns === 1 ? '' : 's'} stay exactly as they are. You can reactivate the account at any time.`,
      confirmLabel: 'Deactivate',
      tone: 'danger',
      requireReason: { label: 'Reason', placeholder: 'For example: left the university' },
    });
    if (res.confirmed) this.deactivate.mutate({ id: l.id, reason: res.reason });
  }
}
