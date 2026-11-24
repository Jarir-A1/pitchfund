import { ChangeDetectionStrategy, Component, computed, inject, input, output, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { QueryClient, injectMutation, injectQuery } from '@tanstack/angular-query';
import {
  LucideArrowLeftRight,
  LucideCheck,
  LucideFileText,
  LucideKeyRound,
  LucideLogOut,
  LucidePencil,
  LucideShieldCheck,
  LucideTrash2,
  LucideWallet,
} from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../core/api';
import { AuthService, ME_KEY, homeFor, type Me, type Membership } from '../../core/auth';
import { date, money, num } from '../../core/format';
import { accountKeys, type DataNotice, type Demographics, type MyWallet, type Profile } from '../../core/queries/account';
import { ToastService } from '../../core/toast';
import { Badge, StatusBadge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardFooter, CardHeader, IconTile } from '../../ui/card';
import { Meter } from '../../ui/data';
import { ConfirmService, Dialog } from '../../ui/dialog';
import { Notice, Skeleton } from '../../ui/feedback';
import { Autofocus, Checkbox, Field, Input } from '../../ui/field';
import { Avatar } from '../../ui/identity';
import { PASSWORD_HINT, PasswordInput, passwordProblem } from './password-input';

/* ------------------------------------------------------------------ rename */
/** Create only while open (inside @if), so the field starts fresh each time. */
@Component({
  selector: 'pf-edit-name-dialog',
  imports: [Dialog, Button, Field, Input, Autofocus],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-dialog [open]="true" (openChange)="!$event && closed.emit()" title="Change your name" size="sm" form (submitted)="submit()">
      <pf-field label="Full name" htmlFor="profile-name" [error]="error()">
        <input pfInput id="profile-name" pfAutofocus [value]="name()" [invalid]="!!error()" (input)="name.set($any($event.target).value)" />
      </pf-field>
      <ng-container footer>
        <button pfButton type="button" variant="secondary" (click)="closed.emit()">Cancel</button>
        <button pfButton type="submit" [loading]="save.isPending()">Save</button>
      </ng-container>
    </pf-dialog>
  `,
})
export class EditNameDialog {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  readonly current = input.required<string>();
  readonly closed = output<void>();
  protected readonly name = signal('');
  protected readonly error = signal<string | null>(null);

  ngOnInit(): void {
    this.name.set(this.current());
  }

  protected readonly save = injectMutation(() => ({
    mutationFn: () => this.api.patch('/me/profile', { full_name: this.name().trim() }),
    onSuccess: () => {
      this.toast.success('Name updated.');
      void this.qc.invalidateQueries({ queryKey: accountKeys.profile });
      void this.qc.invalidateQueries({ queryKey: ME_KEY });
      this.closed.emit();
    },
    onError: (e: Error) => this.error.set(errorMessage(e)),
  }));

  protected submit(): void {
    if (this.name().trim()) this.save.mutate();
    else this.error.set('Enter your full name.');
  }
}

/* ------------------------------------------------------------------ password */
type PwErrors = { current?: string; next?: string; again?: string; form?: string };

/** Create only while open, so the fields start empty each time. */
@Component({
  selector: 'pf-change-password-dialog',
  imports: [Dialog, Button, Field, Notice, PasswordInput],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-dialog
      [open]="true"
      (openChange)="!$event && closed.emit()"
      title="Change password"
      description="Other devices are signed out. This one stays signed in."
      size="sm"
      form
      (submitted)="submit()"
    >
      <div class="space-y-4">
        @if (errors().form) {
          <pf-notice tone="danger">{{ errors().form }}</pf-notice>
        }
        <pf-field label="Current password" htmlFor="pw-current" [error]="errors().current">
          <pf-password-input inputId="pw-current" autocomplete="current-password" autofocus [invalid]="!!errors().current" [(value)]="current" />
        </pf-field>
        <pf-field label="New password" htmlFor="pw-new" [error]="errors().next" [hint]="passwordHint">
          <pf-password-input inputId="pw-new" autocomplete="new-password" [invalid]="!!errors().next" [(value)]="next" />
        </pf-field>
        <pf-field label="Repeat the new password" htmlFor="pw-again" [error]="errors().again">
          <pf-password-input inputId="pw-again" autocomplete="new-password" [invalid]="!!errors().again" [(value)]="again" />
        </pf-field>
      </div>
      <ng-container footer>
        <button pfButton type="button" variant="secondary" (click)="closed.emit()">Cancel</button>
        <button pfButton type="submit" [loading]="change.isPending()">Change password</button>
      </ng-container>
    </pf-dialog>
  `,
})
export class ChangePasswordDialog {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  readonly closed = output<void>();
  protected readonly passwordHint = PASSWORD_HINT;
  protected readonly current = signal('');
  protected readonly next = signal('');
  protected readonly again = signal('');
  protected readonly errors = signal<PwErrors>({});

  protected readonly change = injectMutation(() => ({
    mutationFn: () => this.api.post<{ message: string }>('/me/password', { current_password: this.current(), new_password: this.next() }),
    onSuccess: (r: { message: string }) => {
      this.toast.success(r.message);
      this.closed.emit();
    },
    onError: (err: Error) => {
      if (err instanceof ApiError && err.field === 'current_password') this.errors.set({ current: err.message });
      else if (err instanceof ApiError && err.field === 'new_password') this.errors.set({ next: err.message });
      else this.errors.set({ form: errorMessage(err) });
    },
  }));

  protected submit(): void {
    const found: PwErrors = {};
    if (!this.current()) found.current = 'Enter your current password.';
    const p = passwordProblem(this.next());
    if (p) found.next = p;
    if (this.again() !== this.next()) found.again = 'The two passwords do not match.';
    this.errors.set(found);
    if (Object.keys(found).length === 0) this.change.mutate();
  }
}

/* ------------------------------------------------------------------ wallets */
@Component({
  selector: 'pf-wallet-row',
  imports: [RouterLink, StatusBadge, Skeleton, Meter, Button],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block px-4 py-4 sm:px-5' },
  template: `
    @let m = membership();
    <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
      <div class="min-w-0">
        <div class="truncate text-[14px] font-semibold">{{ m.title }}</div>
        @if (m.team_name) {
          <div class="text-[12.5px] text-fg-muted">Team {{ m.team_name }}</div>
        }
      </div>
      <pf-status-badge [status]="m.status" />
    </div>
    @if (wallet.isPending()) {
      <pf-skeleton class="h-14" />
    } @else if (wallet.data(); as w) {
      <div class="space-y-3">
        <dl class="grid grid-cols-3 gap-3">
          <div>
            <dt class="text-[12px] uppercase tracking-[0.04em] text-fg-subtle">Balance</dt>
            <dd class="num mt-0.5 text-[18px] font-semibold text-funding">{{ money(w.balance) }}</dd>
          </div>
          <div>
            <dt class="text-[12px] uppercase tracking-[0.04em] text-fg-subtle">Invested</dt>
            <dd class="num mt-0.5 text-[18px] font-semibold">{{ money(w.invested) }}</dd>
          </div>
          <div>
            <dt class="text-[12px] uppercase tracking-[0.04em] text-fg-subtle">Opening</dt>
            <dd class="num mt-0.5 text-[18px] font-semibold text-fg-muted">{{ money(w.opening) }}</dd>
          </div>
        </dl>
        <pf-meter [value]="w.distinct_teams" [max]="w.min_required > 1 ? w.min_required : 1" [tone]="w.complete ? 'funding' : 'primary'" size="sm" label="Teams backed">
          <span value>Backed <span class="num">{{ num(w.distinct_teams) }}</span> of at least <span class="num">{{ num(w.min_required) }}</span> teams</span>
          <span value>{{ w.complete ? 'Complete' : num(w.remaining_to_complete) + ' to go' }}</span>
        </pf-meter>
        <a pfButton size="sm" variant="secondary" [routerLink]="m.role === 'investor' ? '/investor/c/' + m.campaign_id + '/portfolio' : '/student/c/' + m.campaign_id + '/wallet'">
          {{ m.role === 'investor' ? 'Open portfolio' : 'Open wallet' }}
        </a>
      </div>
    } @else {
      <p class="text-[13px] text-fg-muted">No wallet for this campaign yet.</p>
    }
  `,
})
export class WalletRow {
  private readonly api = inject(Api);
  readonly membership = input.required<Membership>();
  protected readonly money = money;
  protected readonly num = num;
  protected readonly wallet = injectQuery(() => ({
    queryKey: ['wallet', this.membership().campaign_id],
    queryFn: () => this.api.get<MyWallet>(`/campaigns/${this.membership().campaign_id}/wallet`),
    retry: false,
  }));
}

@Component({
  selector: 'pf-wallets-card',
  imports: [Card, CardHeader, IconTile, WalletRow, LucideWallet],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-card>
      <pf-card-header title="My wallets" description="One wallet for each campaign you take part in.">
        <pf-icon-tile icon tone="funding"><svg lucideWallet></svg></pf-icon-tile>
      </pf-card-header>
      <div class="divide-y divide-line">
        @for (m of memberships(); track m.campaign_id) {
          <pf-wallet-row [membership]="m" />
        }
      </div>
    </pf-card>
  `,
})
export class WalletsCard {
  readonly memberships = input.required<Membership[]>();
}

/* ------------------------------------------------------------------ fairness declaration (NFR6) */
const LANGUAGE_LABEL: Record<string, string> = {
  english_first: 'English is my first language',
  english_additional: 'English is an additional language',
  prefer_not: 'I prefer not to say',
};
const RESIDENCY_LABEL: Record<string, string> = {
  domestic: 'Domestic student',
  international: 'International student',
  prefer_not: 'I prefer not to say',
};

@Component({
  selector: 'pf-fairness-card',
  imports: [Card, CardHeader, CardBody, CardFooter, IconTile, Badge, Skeleton, Notice, Field, Input, Checkbox, Button, LucideShieldCheck, LucideCheck, LucidePencil, LucideTrash2],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-card>
      <pf-card-header title="Fairness check (optional)" description="Help us test whether the AI Judge treats everyone equally.">
        <pf-icon-tile icon tone="ai"><svg lucideShieldCheck></svg></pf-icon-tile>
        @if (q.data()?.declared) {
          <pf-badge actions tone="success" dot>Shared</pf-badge>
        }
      </pf-card-header>
      <pf-card-body class="space-y-4">
        @if (q.isPending()) {
          <pf-skeleton class="h-24" />
        } @else if (q.data(); as d) {
          <p class="text-[13.5px] leading-relaxed text-fg-muted">{{ d.purpose }}</p>
          @if (!d.declared || editing()) {
            <form (submit)="$event.preventDefault(); canSave() && save.mutate()" class="space-y-4">
              <pf-field label="Language background" htmlFor="fair-lang">
                <select pfInput id="fair-lang" [value]="lang()" (change)="langEdit.set($any($event.target).value)">
                  <option value="">Choose one</option>
                  @for (o of d.language_options; track o) {
                    <option [value]="o" [selected]="o === lang()">{{ languageLabel[o] ?? o }}</option>
                  }
                </select>
              </pf-field>
              <pf-field label="Residency" htmlFor="fair-res">
                <select pfInput id="fair-res" [value]="res()" (change)="resEdit.set($any($event.target).value)">
                  <option value="">Choose one</option>
                  @for (o of d.residency_options; track o) {
                    <option [value]="o" [selected]="o === res()">{{ residencyLabel[o] ?? o }}</option>
                  }
                </select>
              </pf-field>
              <pf-checkbox
                [checked]="consent()"
                (checkedChange)="consentEdit.set($event)"
                label="I agree that my answers are used for this purpose only, and only as group totals."
                description="You can delete them at any time."
              />
              <div class="flex gap-2">
                <button pfButton type="submit" [disabled]="!canSave()" [loading]="save.isPending()"><svg lucideCheck></svg>Save my answers</button>
                @if (d.declared) {
                  <button pfButton type="button" variant="secondary" (click)="editing.set(false)">Cancel</button>
                }
              </div>
            </form>
          } @else {
            <dl class="grid grid-cols-[minmax(120px,40%)_1fr] gap-y-2 text-[13.5px]">
              <dt class="text-fg-muted">Language</dt>
              <dd>{{ languageLabel[d.language_background ?? ''] ?? d.language_background }}</dd>
              <dt class="text-fg-muted">Residency</dt>
              <dd>{{ residencyLabel[d.residency ?? ''] ?? d.residency }}</dd>
              <dt class="text-fg-muted">Consent given</dt>
              <dd>{{ date(d.consented_at) }}</dd>
            </dl>
          }
        } @else {
          <pf-notice tone="warning">{{ errorText() }}</pf-notice>
        }
      </pf-card-body>
      @if (q.data()?.declared && !editing()) {
        <pf-card-footer>
          <button pfButton size="sm" variant="secondary" (click)="editing.set(true)"><svg lucidePencil></svg>Change</button>
          <button pfButton size="sm" variant="ghost" [loading]="remove.isPending()" (click)="ask()"><svg lucideTrash2></svg>Delete my answers</button>
        </pf-card-footer>
      }
    </pf-card>
  `,
})
export class FairnessCard {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  protected readonly languageLabel = LANGUAGE_LABEL;
  protected readonly residencyLabel = RESIDENCY_LABEL;
  protected readonly date = date;

  protected readonly q = injectQuery(() => ({
    queryKey: accountKeys.demographics,
    queryFn: () => this.api.get<Demographics>('/me/demographics'),
  }));
  protected readonly langEdit = signal<string | null>(null);
  protected readonly resEdit = signal<string | null>(null);
  protected readonly consentEdit = signal<boolean | null>(null);
  protected readonly editing = signal(false);

  protected readonly lang = computed(() => this.langEdit() ?? this.q.data()?.language_background ?? '');
  protected readonly res = computed(() => this.resEdit() ?? this.q.data()?.residency ?? '');
  protected readonly consent = computed(() => this.consentEdit() ?? !!this.q.data()?.declared);
  protected readonly canSave = computed(() => !!this.lang() && !!this.res() && this.consent());
  protected readonly errorText = computed(() => errorMessage(this.q.error()));

  private store(data: Demographics): void {
    this.qc.setQueryData(accountKeys.demographics, data);
    this.langEdit.set(null);
    this.resEdit.set(null);
    this.consentEdit.set(null);
  }

  protected readonly save = injectMutation(() => ({
    mutationFn: () =>
      this.api.put<Demographics>('/me/demographics', { language_background: this.lang(), residency: this.res(), consent: this.consent() }),
    onSuccess: (data: Demographics) => {
      this.store(data);
      this.editing.set(false);
      this.toast.success('Your answers are saved.');
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected readonly remove = injectMutation(() => ({
    mutationFn: () => this.api.delete<Demographics>('/me/demographics'),
    onSuccess: (data: Demographics) => {
      this.store(data);
      this.toast.success('Your answers were deleted.');
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected async ask(): Promise<void> {
    const r = await this.confirm.ask({
      title: 'Delete your answers?',
      message: 'This withdraws your consent and removes what you declared. It does not affect your marks or your team.',
      confirmLabel: 'Delete my answers',
      tone: 'danger',
    });
    if (r.confirmed) this.remove.mutate();
  }
}

/* ------------------------------------------------------------------ data notices (FR33) */
@Component({
  selector: 'pf-notice-row',
  imports: [Badge, Skeleton, Button, LucideCheck],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block px-4 py-4 sm:px-5' },
  template: `
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="text-[14px] font-semibold">{{ membership().title }}</div>
      @if (q.data(); as n) {
        @if (n.acknowledged) {
          <pf-badge tone="success"><svg lucideCheck></svg>Acknowledged {{ date(n.acknowledged_at) }}</pf-badge>
        } @else {
          <pf-badge tone="warning" dot>Needs your acknowledgement</pf-badge>
        }
      }
    </div>
    @if (q.isPending()) {
      <pf-skeleton class="mt-3 h-10" />
    } @else if (q.data(); as n) {
      <p class="mt-1 text-[12.5px] text-fg-muted">
        Kept for <span class="num">{{ n.retention_days }}</span> days after the campaign ends. Set by {{ n.lecturer_name }}.
      </p>
      <details class="group mt-2">
        <summary class="cursor-pointer text-[13px] font-medium text-link">Read the notice</summary>
        <p class="mt-2 whitespace-pre-line rounded-[var(--r)] border border-line bg-surface-2 p-3 text-[13px] leading-relaxed">{{ n.text }}</p>
      </details>
      @if (n.can_acknowledge) {
        <button pfButton size="sm" class="mt-3" [loading]="ack.isPending()" (click)="ack.mutate()"><svg lucideCheck></svg>I have read this</button>
      }
    } @else {
      <p class="mt-2 text-[13px] text-fg-muted">The notice could not be loaded.</p>
    }
  `,
})
export class NoticeRow {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  readonly membership = input.required<Membership>();
  protected readonly date = date;
  protected readonly q = injectQuery(() => ({
    queryKey: accountKeys.notice(this.membership().campaign_id),
    queryFn: () => this.api.get<DataNotice>(`/me/notices/${this.membership().campaign_id}`),
    retry: false,
  }));
  protected readonly ack = injectMutation(() => ({
    mutationFn: () => this.api.post(`/me/notices/${this.membership().campaign_id}/ack`),
    onSuccess: () => {
      this.toast.success('Thank you. Your acknowledgement is recorded.');
      void this.qc.invalidateQueries({ queryKey: accountKeys.notice(this.membership().campaign_id) });
      void this.qc.invalidateQueries({ queryKey: ME_KEY });
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));
}

@Component({
  selector: 'pf-notices-card',
  imports: [Card, CardHeader, IconTile, NoticeRow, LucideFileText],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-card>
      <pf-card-header title="Data notices" description="How each campaign handles your work and data.">
        <pf-icon-tile icon><svg lucideFileText></svg></pf-icon-tile>
      </pf-card-header>
      <div class="divide-y divide-line">
        @for (m of memberships(); track m.campaign_id) {
          <pf-notice-row [membership]="m" />
        }
      </div>
    </pf-card>
  `,
})
export class NoticesCard {
  readonly memberships = input.required<Membership[]>();
}

/* ------------------------------------------------------------------ session */
type DemoAccounts = { accounts: { demo_key: string; full_name: string; email: string; role: string; role_label: string }[] };

@Component({
  selector: 'pf-session-card',
  imports: [Card, CardHeader, CardBody, IconTile, Notice, Button, Skeleton, Avatar, Badge, LucideKeyRound, LucideArrowLeftRight, LucideLogOut],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    <pf-card>
      <pf-card-header title="Security"><pf-icon-tile icon><svg lucideKeyRound></svg></pf-icon-tile></pf-card-header>
      <pf-card-body class="space-y-3">
        @if (!me().user.email_verified) {
          <pf-notice tone="warning" title="Your email is not confirmed yet.">
            <button pfButton size="sm" variant="secondary" class="mt-2" [loading]="resend.isPending()" (click)="resend.mutate()">Send a new link</button>
          </pf-notice>
        }
        <div class="flex flex-wrap gap-2">
          <button pfButton variant="secondary" size="sm" (click)="changePassword.emit()"><svg lucideKeyRound></svg>Change password</button>
          <button pfButton variant="secondary" size="sm" [loading]="revoke.isPending()" (click)="revoke.mutate()">Sign out other devices</button>
        </div>
        @if (profile()?.last_login_at) {
          <p class="text-[12.5px] text-fg-subtle">Last sign-in {{ date(profile()?.last_login_at) }}.</p>
        }
      </pf-card-body>
    </pf-card>

    @if (me().demo_mode) {
      <pf-card>
        <pf-card-header title="Switch demo account" description="Try the app as another role. No password needed.">
          <pf-icon-tile icon><svg lucideArrowLeftRight></svg></pf-icon-tile>
        </pf-card-header>
        <pf-card-body class="space-y-2">
          @if (demo.isPending()) {
            <pf-skeleton class="h-24" />
          } @else if (demo.data(); as d) {
            <ul class="space-y-1.5">
              @for (a of d.accounts; track a.demo_key) {
                @let current = a.email === me().user.email;
                <li>
                  <button
                    type="button"
                    [disabled]="current || switchTo.isPending()"
                    (click)="switchTo.mutate(a.demo_key)"
                    class="flex w-full items-center gap-3 rounded-[var(--r)] border border-line bg-surface px-3 py-2 text-left hover:bg-surface-2 disabled:cursor-default disabled:opacity-70 disabled:hover:bg-surface"
                  >
                    <pf-avatar [name]="a.full_name" size="sm" />
                    <span class="min-w-0 flex-1">
                      <span class="block truncate text-[13.5px] font-medium">{{ a.full_name }}</span>
                      <span class="block text-[12px] text-fg-muted">{{ a.role_label }}</span>
                    </span>
                    @if (current) {
                      <pf-badge tone="primary">You</pf-badge>
                    }
                  </button>
                </li>
              }
            </ul>
          } @else {
            <p class="text-[13px] text-fg-muted">Demo accounts are not available.</p>
          }
        </pf-card-body>
      </pf-card>
    }

    <pf-card>
      <pf-card-header title="Session" />
      <pf-card-body>
        <p class="mb-3 text-[13px] text-fg-muted">Signed in as {{ me().user.email }}.</p>
        <button pfButton variant="secondary" [loading]="leaving()" (click)="out()"><svg lucideLogOut></svg>Sign out</button>
      </pf-card-body>
    </pf-card>
  `,
})
export class SessionCard {
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);

  readonly me = input.required<Me>();
  readonly profile = input<Profile | undefined>();
  readonly changePassword = output<void>();
  protected readonly date = date;
  protected readonly leaving = signal(false);

  protected readonly demo = injectQuery(() => ({
    queryKey: ['demo-accounts'],
    queryFn: () => this.api.get<DemoAccounts>('/demo/accounts'),
    enabled: this.me().demo_mode,
    staleTime: 300_000,
    retry: false,
  }));

  protected readonly switchTo = injectMutation(() => ({
    mutationFn: (key: string) => this.api.post('/demo/switch', { demo_key: key }),
    onSuccess: async () => {
      const fresh = await this.auth.loadSignedInUser();
      this.toast.success(`Now signed in as ${fresh?.user.full_name ?? 'another account'}.`);
      await this.router.navigateByUrl(homeFor(fresh), { replaceUrl: true });
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected readonly revoke = injectMutation(() => ({
    mutationFn: () => this.api.post<{ message: string }>('/me/sessions/revoke-others'),
    onSuccess: (r: { message: string }) => this.toast.success(r.message),
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected readonly resend = injectMutation(() => ({
    mutationFn: () => this.api.post<{ message: string; dev_link?: string | null }>('/auth/verify-email/resend'),
    onSuccess: (r: { message: string; dev_link?: string | null }) =>
      this.toast.success(r.message, r.dev_link ? { description: r.dev_link, duration: 15000 } : undefined),
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected async out(): Promise<void> {
    const r = await this.confirm.ask({ title: 'Sign out?', message: 'You will need to sign in again to continue.', confirmLabel: 'Sign out' });
    if (!r.confirmed) return;
    this.leaving.set(true);
    await this.auth.signOut();
  }
}
