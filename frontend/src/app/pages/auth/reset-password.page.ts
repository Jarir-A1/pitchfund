import { ChangeDetectionStrategy, Component, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { injectMutation } from '@tanstack/angular-query';
import { Api, ApiError } from '../../core/api';
import { AuthService, homeFor } from '../../core/auth';
import { ToastService } from '../../core/toast';
import { AuthLayout } from '../../features/account/auth-layout';
import { PASSWORD_HINT, PasswordInput, passwordProblem } from '../../features/account/password-input';
import { Button } from '../../ui/button';
import { Notice } from '../../ui/feedback';
import { Field } from '../../ui/field';

type Errors = { password?: string; confirm?: string; form?: string };

@Component({
  selector: 'pf-reset-password-page',
  imports: [RouterLink, AuthLayout, PasswordInput, Button, Notice, Field],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (linkBroken()) {
      <pf-auth-layout title="This link has expired">
        <div class="space-y-4">
          <pf-notice tone="warning">Reset links work once and expire after a short time. Ask for a new one.</pf-notice>
          <a pfButton size="lg" block routerLink="/forgot-password">Send a new link</a>
        </div>
      </pf-auth-layout>
    } @else {
      <pf-auth-layout title="Choose a new password" subtitle="You will be signed out of other devices.">
        <form (submit)="submit($event)" novalidate class="space-y-4">
          @if (errors().form) {
            <pf-notice tone="danger">{{ errors().form }}</pf-notice>
          }
          <pf-field label="New password" htmlFor="password" [error]="errors().password" [hint]="passwordHint">
            <pf-password-input
              inputId="password"
              autocomplete="new-password"
              autofocus
              [invalid]="!!errors().password"
              [(value)]="password"
              (valueChange)="clear('password')"
            />
          </pf-field>
          <pf-field label="Repeat the new password" htmlFor="confirm" [error]="errors().confirm">
            <pf-password-input inputId="confirm" autocomplete="new-password" [invalid]="!!errors().confirm" [(value)]="confirm" (valueChange)="clear('confirm')" />
          </pf-field>
          <button pfButton type="submit" size="lg" block [loading]="reset.isPending()">
            {{ reset.isPending() ? 'Saving' : 'Save password' }}
          </button>
        </form>
        <div footer><a routerLink="/login">Back to sign in</a></div>
      </pf-auth-layout>
    }
  `,
})
export class ResetPasswordPage {
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly toast = inject(ToastService);

  readonly token = input.required<string>();
  protected readonly passwordHint = PASSWORD_HINT;
  protected readonly password = signal('');
  protected readonly confirm = signal('');
  protected readonly errors = signal<Errors>({});
  protected readonly linkBroken = signal(false);

  protected readonly reset = injectMutation(() => ({
    mutationFn: () => this.api.post('/auth/reset-password', { token: this.token(), password: this.password() }),
    onSuccess: async () => {
      this.toast.success('Password changed. You are signed in.');
      const fresh = await this.auth.loadSignedInUser();
      await this.router.navigateByUrl(homeFor(fresh), { replaceUrl: true });
    },
    onError: (err: Error) => {
      if (err instanceof ApiError && err.field === 'password') this.errors.set({ password: err.message });
      else if (err instanceof ApiError && err.field === null && err.status < 500 && /link|token|expired/i.test(err.message)) this.linkBroken.set(true);
      else this.errors.set({ form: err.message || 'Could not change the password.' });
    },
  }));

  protected clear(field: 'password' | 'confirm'): void {
    this.errors.update((x) => ({ ...x, [field]: undefined, form: field === 'password' ? undefined : x.form }));
  }

  protected submit(e: Event): void {
    e.preventDefault();
    const next: Errors = {};
    const problem = passwordProblem(this.password());
    if (problem) next.password = problem;
    if (this.confirm() !== this.password()) next.confirm = 'The two passwords do not match.';
    this.errors.set(next);
    if (Object.keys(next).length === 0) this.reset.mutate();
  }
}
