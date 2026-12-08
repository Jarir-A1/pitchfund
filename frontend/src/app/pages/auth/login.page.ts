import { ChangeDetectionStrategy, Component, effect, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { injectMutation } from '@tanstack/angular-query';
import {
  LucideArrowRight,
  LucideEye,
  LucideEyeOff,
  LucideKeyRound,
  LucideMail,
} from '@lucide/angular';
import { Api, ApiError } from '../../core/api';
import { AuthService, homeFor, safeNext } from '../../core/auth';
import { AuthBrand } from '../../features/account/auth-brand';
import { Button } from '../../ui/button';
import { LogoMark } from '../../ui/logo';
import { Notice } from '../../ui/feedback';
import { Autofocus, Checkbox, Field, Input, InputGroup } from '../../ui/field';

type Errors = { email?: string; password?: string; form?: string };

const REMEMBER_KEY = 'pitchfund.lastEmail';
/** The email remembered from the last sign-in, or '' (also when storage is blocked). */
function rememberedEmail(): string {
  try {
    return localStorage.getItem(REMEMBER_KEY) ?? '';
  } catch {
    return '';
  }
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

@Component({
  selector: 'pf-login-page',
  imports: [
    RouterLink,
    AuthBrand,
    LogoMark,
    LucideArrowRight,
    LucideMail,
    LucideKeyRound,
    LucideEye,
    LucideEyeOff,
    Button,
    Notice,
    Autofocus,
    Checkbox,
    Field,
    Input,
    InputGroup,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  // A large glass card over the ambient backdrop (".pf-auth" strengthens it, styles.css).
  host: { class: 'pf-auth flex min-h-dvh items-center justify-center px-3 py-6 sm:px-6 sm:py-10 lg:py-4' },
  template: `
    <div class="glass-strong grid w-full max-w-[1120px] overflow-hidden rounded-[28px] lg:min-h-[min(740px,calc(100dvh-2rem))] lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
    <pf-auth-brand headingLevel="h1" [lead]="true" />

    <!-- Form -->
    <section class="flex items-center justify-center px-5 py-10 sm:px-12">
      <main id="main" class="w-full max-w-[400px]">
        <div class="mb-8 flex items-center gap-2.5 lg:hidden">
          <pf-logo-mark class="size-8" />
          <span class="text-[16px] font-semibold">PitchFund</span>
        </div>
        <h2 class="text-[24px] font-semibold tracking-tight">Sign in</h2>
        <p class="mt-1 text-[14px] text-fg-muted">Students and lecturers use their university email. Invited investors use the email the invitation was sent to.</p>

        <form (submit)="submit($event)" novalidate class="mt-7 space-y-4">
          @if (errors().form) {
            <pf-notice tone="danger">{{ errors().form }}</pf-notice>
          }
          <pf-field label="Email" htmlFor="email" [error]="errors().email">
            <pf-input-group>
              <svg leading lucideMail></svg>
              <input
                pfInput
                id="email"
                type="email"
                inputmode="email"
                autocomplete="username"
                placeholder="you@mail.apu.edu.my"
                [value]="email()"
                [invalid]="!!errors().email"
                (input)="email.set($any($event.target).value); clear('email')"
                [pfAutofocus]="!remembered"
              />
            </pf-input-group>
          </pf-field>
          <pf-field label="Password" htmlFor="password" [error]="errors().password">
            <a aside routerLink="/forgot-password" class="text-[12.5px]">Forgot password?</a>
            <pf-input-group trailing>
              <svg leading lucideKeyRound></svg>
              <input
                pfInput
                id="password"
                [pfAutofocus]="remembered"
                [type]="showPassword() ? 'text' : 'password'"
                autocomplete="current-password"
                placeholder="Your password"
                [value]="password()"
                [invalid]="!!errors().password"
                (input)="password.set($any($event.target).value); clear('password')"
              />
              <button
                trailing
                type="button"
                (click)="showPassword.set(!showPassword())"
                class="inline-flex size-8 items-center justify-center rounded-[8px] text-fg-subtle hover:bg-[var(--glass-hover)] hover:text-fg"
                [attr.aria-label]="showPassword() ? 'Hide password' : 'Show password'"
              >
                @if (showPassword()) {
                  <svg lucideEyeOff class="size-4"></svg>
                } @else {
                  <svg lucideEye class="size-4"></svg>
                }
              </button>
            </pf-input-group>
          </pf-field>
          <pf-checkbox [(checked)]="remember" label="Keep me signed in on this device" />
          <button pfButton type="submit" size="lg" block [loading]="login.isPending()">
            {{ login.isPending() ? 'Signing in' : 'Sign in' }}
            @if (!login.isPending()) {
              <svg lucideArrowRight class="order-last"></svg>
            }
          </button>
        </form>

        <p class="mt-5 text-center text-[13.5px] text-fg-muted">
          Student without an account? <a routerLink="/signup">Create one with your university email</a>
        </p>

        <p class="mt-10 text-center text-[12px] text-fg-subtle">PitchFund · Asia Pacific University · Final Year Project</p>
      </main>
    </section>
    </div>
  `,
})
export class LoginPage {
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);

  /** `?next=` from the address bar (bound by the router). */
  readonly next = input<string | undefined>();

  /**
   * Read before the first render, so the page knows which field to focus: the password field when
   * an email is remembered, the email field otherwise. (Deciding after render lost the race with
   * the email field's own autofocus.)
   */
  protected readonly remembered = rememberedEmail();
  protected readonly email = signal(this.remembered);
  protected readonly password = signal('');
  protected readonly remember = signal(true);
  protected readonly showPassword = signal(false);
  protected readonly errors = signal<Errors>({});

  protected readonly login = injectMutation(() => ({
    mutationFn: () => this.api.post('/auth/login', { email: this.email().trim(), password: this.password(), remember: this.remember() }),
    onSuccess: async () => {
      try {
        if (this.remember()) localStorage.setItem(REMEMBER_KEY, this.email().trim());
        else localStorage.removeItem(REMEMBER_KEY);
      } catch {
        /* ignore */
      }
      await this.afterSignIn();
    },
    onError: (err: Error) => {
      if (err instanceof ApiError && (err.field === 'email' || err.field === 'password')) this.errors.set({ [err.field]: err.message });
      else this.errors.set({ form: err.message || 'Sign in failed.' });
    },
  }));

  constructor() {
    // Already signed in: go home.
    effect(() => {
      const me = this.auth.me.data();
      if (me && !this.auth.switching()) void this.router.navigateByUrl(safeNext(this.next()) ?? homeFor(me), { replaceUrl: true });
    });
  }

  protected clear(field: 'email' | 'password'): void {
    this.errors.update((x) => ({ ...x, [field]: undefined, form: undefined }));
  }

  protected submit(e: Event): void {
    e.preventDefault();
    const next: Errors = {};
    const email = this.email().trim();
    if (!email) next.email = 'Enter your university email.';
    else if (!EMAIL_RE.test(email)) next.email = 'That is not a valid email address.';
    if (!this.password()) next.password = 'Enter your password.';
    this.errors.set(next);
    if (Object.keys(next).length === 0) this.login.mutate();
  }

  private async afterSignIn(): Promise<void> {
    await this.auth.switchTo((me) => safeNext(this.next()) ?? homeFor(me));
  }
}
