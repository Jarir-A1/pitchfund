import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { injectMutation, injectQuery } from '@tanstack/angular-query';
import { LucideUser } from '@lucide/angular';
import { Api, ApiError } from '../../core/api';
import type { components } from '../../core/api-types';
import { AuthService, ROLE_LABEL, homeFor } from '../../core/auth';
import { date } from '../../core/format';
import { ToastService } from '../../core/toast';
import { AuthLayout } from '../../features/account/auth-layout';
import { PASSWORD_HINT, PasswordInput, passwordProblem } from '../../features/account/password-input';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Notice, Skeleton } from '../../ui/feedback';
import { Field, Input, InputGroup } from '../../ui/field';

type Invite = components['schemas']['InviteDetailsOut'];
type Errors = { full_name?: string; password?: string; form?: string };

@Component({
  selector: 'pf-invite-page',
  imports: [RouterLink, LucideUser, AuthLayout, PasswordInput, Badge, Button, Notice, Skeleton, Field, Input, InputGroup],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (invite.isPending()) {
      <pf-auth-layout title="Your invitation">
        <div class="space-y-3">
          <pf-skeleton class="h-16" />
          <pf-skeleton class="h-9" />
          <pf-skeleton class="h-9" />
        </div>
      </pf-auth-layout>
    } @else if (invalidMessage(); as message) {
      <pf-auth-layout title="This invitation cannot be used">
        <div class="space-y-4">
          <pf-notice tone="warning">{{ message }}</pf-notice>
          <p class="text-[13.5px] text-fg-muted">Ask the person who invited you to send a new invitation.</p>
          <a pfButton variant="secondary" block routerLink="/login">Go to sign in</a>
        </div>
      </pf-auth-layout>
    } @else if (invite.data(); as d) {
      <pf-auth-layout title="Accept your invitation" subtitle="Set your name and a password to finish.">
        <form (submit)="submit($event)" novalidate class="space-y-4">
          <div class="rounded-[var(--r-lg)] border border-line bg-surface-2 p-4">
            <dl class="grid grid-cols-[minmax(120px,40%)_1fr] gap-y-2 text-[13.5px]">
              <dt class="pr-4 text-fg-muted">Email</dt>
              <dd class="min-w-0 break-all text-fg">{{ d.email }}</dd>
              <dt class="pr-4 text-fg-muted">Role</dt>
              <dd class="min-w-0 text-fg"><pf-badge tone="primary">{{ roleLabel[d.role] }}</pf-badge></dd>
              @if (d.campaign_title) {
                <dt class="pr-4 text-fg-muted">Campaign</dt>
                <dd class="min-w-0 text-fg">{{ d.campaign_title }}</dd>
              }
              @if (d.team_name) {
                <dt class="pr-4 text-fg-muted">Team</dt>
                <dd class="min-w-0 text-fg">{{ d.team_name }}</dd>
              }
              @if (d.invited_by) {
                <dt class="pr-4 text-fg-muted">Invited by</dt>
                <dd class="min-w-0 text-fg">{{ d.invited_by }}</dd>
              }
              <dt class="pr-4 text-fg-muted">Valid until</dt>
              <dd class="min-w-0 text-fg">{{ date(d.expires_at) }}</dd>
            </dl>
          </div>
          @if (errors().form) {
            <pf-notice tone="danger">{{ errors().form }}</pf-notice>
          }
          <pf-field label="Full name" htmlFor="full_name" [error]="errors().full_name">
            <pf-input-group>
              <svg leading lucideUser></svg>
              <input
                pfInput
                id="full_name"
                autocomplete="name"
                [value]="fullName()"
                [invalid]="!!errors().full_name"
                (input)="nameEdit.set($any($event.target).value); clear('full_name')"
              />
            </pf-input-group>
          </pf-field>
          <pf-field label="Choose a password" htmlFor="password" [error]="errors().password" [hint]="passwordHint">
            <pf-password-input
              inputId="password"
              autocomplete="new-password"
              autofocus
              [invalid]="!!errors().password"
              [(value)]="password"
              (valueChange)="clear('password')"
            />
          </pf-field>
          <button pfButton type="submit" size="lg" block [loading]="accept.isPending()">
            {{ accept.isPending() ? 'Creating account' : 'Create my account' }}
          </button>
        </form>
      </pf-auth-layout>
    }
  `,
})
export class InvitePage {
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);

  readonly token = input.required<string>();
  protected readonly roleLabel = ROLE_LABEL;
  protected readonly date = date;
  protected readonly passwordHint = PASSWORD_HINT;
  protected readonly nameEdit = signal<string | null>(null);
  protected readonly password = signal('');
  protected readonly errors = signal<Errors>({});

  protected readonly invite = injectQuery(() => ({
    queryKey: ['invite', this.token()],
    queryFn: () => this.api.get<Invite>(`/auth/invite/${this.token()}`),
    retry: false,
  }));

  protected readonly fullName = computed(() => this.nameEdit() ?? this.invite.data()?.full_name ?? '');

  protected readonly invalidMessage = computed(() => {
    if (this.invite.isError()) return this.invite.error()?.message || 'This invitation cannot be used.';
    const d = this.invite.data();
    if (d && !d.valid) return d.message ?? 'This invitation cannot be used.';
    return null;
  });

  protected readonly accept = injectMutation(() => ({
    mutationFn: () =>
      this.api.post(`/auth/invite/${this.token()}/accept`, { full_name: this.fullName().trim() || null, password: this.password() }),
    onSuccess: async () => {
      this.toast.success('Your account is ready.');
      const fresh = await this.auth.loadSignedInUser();
      await this.router.navigateByUrl(homeFor(fresh), { replaceUrl: true });
    },
    onError: (err: Error) => {
      if (err instanceof ApiError && (err.field === 'full_name' || err.field === 'password')) this.errors.set({ [err.field]: err.message });
      else this.errors.set({ form: err.message || 'Could not accept the invitation.' });
    },
  }));

  protected clear(field: 'full_name' | 'password'): void {
    this.errors.update((x) => ({ ...x, [field]: undefined, form: field === 'password' ? undefined : x.form }));
  }

  protected submit(e: Event): void {
    e.preventDefault();
    const next: Errors = {};
    if (!this.fullName().trim()) next.full_name = 'Enter your full name.';
    const problem = passwordProblem(this.password());
    if (problem) next.password = problem;
    this.errors.set(next);
    if (Object.keys(next).length === 0) this.accept.mutate();
  }
}
