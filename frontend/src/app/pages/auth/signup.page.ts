import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { injectMutation } from '@tanstack/angular-query';
import { LucideMail, LucideMailCheck, LucideUser } from '@lucide/angular';
import { Api, ApiError } from '../../core/api';
import type { components } from '../../core/api-types';
import { AuthLayout } from '../../features/account/auth-layout';
import { DevLink } from '../../features/account/dev-link';
import { PASSWORD_HINT, PasswordInput, passwordProblem } from '../../features/account/password-input';
import { Button } from '../../ui/button';
import { Notice } from '../../ui/feedback';
import { Autofocus, Field, Input, InputGroup } from '../../ui/field';

type SignupOut = components['schemas']['SignupOut'];
type Errors = { full_name?: string; email?: string; password?: string; form?: string };
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

@Component({
  selector: 'pf-signup-page',
  imports: [RouterLink, LucideMail, LucideMailCheck, LucideUser, AuthLayout, DevLink, PasswordInput, Button, Notice, Autofocus, Field, Input, InputGroup],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (signup.data(); as done) {
      <pf-auth-layout title="Check your email" [subtitle]="'We sent a link to ' + done.email + '.'">
        <div class="space-y-4">
          <div class="flex items-start gap-3 rounded-[var(--r-lg)] border border-line bg-surface-2 p-4 text-[13.5px] text-fg-muted">
            <svg lucideMailCheck class="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true"></svg>
            <p>{{ done.message }} Open the link to confirm your address. Then you can join your team.</p>
          </div>
          @if (done.dev_link) {
            <pf-dev-link [link]="done.dev_link" />
          }
          <a pfButton variant="secondary" block routerLink="/login">Back to sign in</a>
        </div>
      </pf-auth-layout>
    } @else {
      <pf-auth-layout title="Create your account" subtitle="For students. Use your university email.">
        <form (submit)="submit($event)" novalidate class="space-y-4">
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
                pfAutofocus
                placeholder="As it appears on your student card"
                [value]="fullName()"
                [invalid]="!!errors().full_name"
                (input)="fullName.set($any($event.target).value); clear('full_name')"
              />
            </pf-input-group>
          </pf-field>
          <pf-field label="University email" htmlFor="email" [error]="errors().email">
            <pf-input-group>
              <svg leading lucideMail></svg>
              <input
                pfInput
                id="email"
                type="email"
                inputmode="email"
                autocomplete="email"
                placeholder="you@mail.apu.edu.my"
                [value]="email()"
                [invalid]="!!errors().email"
                (input)="email.set($any($event.target).value); clear('email')"
              />
            </pf-input-group>
          </pf-field>
          <pf-field label="Password" htmlFor="password" [error]="errors().password" [hint]="passwordHint">
            <pf-password-input inputId="password" autocomplete="new-password" [invalid]="!!errors().password" [(value)]="password" (valueChange)="clear('password')" />
          </pf-field>
          <button pfButton type="submit" size="lg" block [loading]="signup.isPending()">
            {{ signup.isPending() ? 'Creating account' : 'Create account' }}
          </button>
          <p class="text-[12.5px] text-fg-subtle">Lecturers and investors do not sign up here. They receive an invitation by email.</p>
        </form>
        <ng-container footer>Already have an account? <a routerLink="/login">Sign in</a></ng-container>
      </pf-auth-layout>
    }
  `,
})
export class SignupPage {
  private readonly api = inject(Api);
  protected readonly passwordHint = PASSWORD_HINT;
  protected readonly fullName = signal('');
  protected readonly email = signal('');
  protected readonly password = signal('');
  protected readonly errors = signal<Errors>({});

  protected readonly signup = injectMutation(() => ({
    mutationFn: () =>
      this.api.post<SignupOut>('/auth/signup', { full_name: this.fullName().trim(), email: this.email().trim(), password: this.password() }),
    onError: (err: Error) => {
      if (err instanceof ApiError && (err.field === 'full_name' || err.field === 'email' || err.field === 'password')) {
        this.errors.set({ [err.field]: err.message });
      } else {
        this.errors.set({ form: err.message || 'Could not create the account.' });
      }
    },
  }));

  protected clear(field: keyof Errors): void {
    this.errors.update((x) => ({ ...x, [field]: undefined, form: undefined }));
  }

  protected submit(e: Event): void {
    e.preventDefault();
    const next: Errors = {};
    if (!this.fullName().trim()) next.full_name = 'Enter your full name.';
    const email = this.email().trim();
    if (!email) next.email = 'Enter your university email.';
    else if (!EMAIL_RE.test(email)) next.email = 'That is not a valid email address.';
    const pw = passwordProblem(this.password());
    if (pw) next.password = pw;
    this.errors.set(next);
    if (Object.keys(next).length === 0) this.signup.mutate();
  }
}
