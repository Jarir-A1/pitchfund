import { ChangeDetectionStrategy, Component, effect, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { injectMutation } from '@tanstack/angular-query';
import {
  LucideArrowRight,
  LucideDynamicIcon,
  LucideEye,
  LucideEyeOff,
  LucideKeyRound,
  LucideListChecks,
  LucideMail,
  LucideScale,
  LucideShieldCheck,
} from '@lucide/angular';
import { Api, ApiError } from '../../core/api';
import { AuthService, homeFor, safeNext } from '../../core/auth';
import { Button } from '../../ui/button';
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

const PRINCIPLES = [
  {
    icon: LucideListChecks,
    title: 'A Coach that only hints',
    text: 'Reads the draft against the rubric and names what is missing. It never writes the work.',
  },
  {
    icon: LucideScale,
    title: 'A Judge that shows its evidence',
    text: "Every score quotes the rubric line and the passage in the team's own proposal, checked word for word.",
  },
  {
    icon: LucideShieldCheck,
    title: 'A lecturer confirms the result',
    text: 'The AI ranking is a proposal. Nothing is published until a person agrees with it.',
  },
];

@Component({
  selector: 'pf-login-page',
  imports: [
    RouterLink,
    LucideDynamicIcon,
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
  host: { class: 'pf-auth flex min-h-dvh items-center justify-center px-3 py-6 sm:px-6 sm:py-10' },
  template: `
    <div class="glass-strong grid w-full max-w-[1120px] overflow-hidden rounded-[28px] lg:min-h-[660px] lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
    <!-- Brand panel -->
    <section class="pf-brand-panel relative hidden flex-col justify-between gap-10 overflow-hidden px-12 py-10 lg:flex">
      <div class="flex items-center gap-2.5">
        <span class="inline-flex size-8 items-center justify-center rounded-[10px] bg-white text-[13px] font-bold text-brand shadow-[inset_0_-1px_0_rgba(0,0,0,0.12),0_4px_12px_-4px_rgba(0,0,0,0.4)]">PF</span>
        <span class="text-[16px] font-semibold tracking-tight">PitchFund</span>
      </div>

      <div class="max-w-[520px]">
        <p class="mb-3 text-[12px] font-semibold uppercase tracking-[0.12em] text-white/75">School of Business and Accounting</p>
        <h1 class="text-[34px] font-semibold leading-[1.15] tracking-tight text-white">The pitch assignment, run as a live funding round.</h1>
        <p class="mt-4 text-[15px] leading-relaxed text-white/80">
          Teams pitch to classmates and invited alumni, who back ideas with virtual dollars. An AI Judge scores each proposal against
          the rubric with quoted evidence, and the lecturer confirms the awards.
        </p>
        <ul class="mt-9 space-y-5">
          @for (p of principles; track p.title) {
            <li class="flex gap-3.5">
              <span class="mt-0.5 inline-flex size-9 shrink-0 items-center justify-center rounded-[12px] border border-white/15 bg-white/10 shadow-[inset_0_1px_0_rgba(255,255,255,0.18)]">
                <svg [lucideIcon]="p.icon" class="size-4 text-white/90" aria-hidden="true"></svg>
              </span>
              <span>
                <span class="block text-[14.5px] font-semibold text-white">{{ p.title }}</span>
                <span class="block text-[13.5px] leading-relaxed text-white/80">{{ p.text }}</span>
              </span>
            </li>
          }
        </ul>
      </div>

      <div class="flex flex-col gap-1 border-t border-white/15 pt-5 text-[12.5px] text-white/75">
        <span>Asia Pacific University · School of Business and Accounting</span>
        <span class="hidden lg:block">Virtual dollars only. No real money.</span>
      </div>
    </section>

    <!-- Form -->
    <section class="flex items-center justify-center px-5 py-10 sm:px-12">
      <main id="main" class="w-full max-w-[400px]">
        <div class="mb-8 flex items-center gap-2.5 lg:hidden">
          <span class="pf-logo size-8 text-[13px]">PF</span>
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

  protected readonly principles = PRINCIPLES;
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
