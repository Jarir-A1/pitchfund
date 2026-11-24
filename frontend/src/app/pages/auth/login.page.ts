import { ChangeDetectionStrategy, Component, ElementRef, afterNextRender, effect, inject, input, signal, viewChild } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { injectMutation, injectQuery } from '@tanstack/angular-query';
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
import { money } from '../../core/format';
import { Badge, StatusBadge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Notice } from '../../ui/feedback';
import { Autofocus, Checkbox, Field, Input, InputGroup, Kbd } from '../../ui/field';
import { Avatar } from '../../ui/identity';

type DemoAccounts = {
  accounts: { demo_key: string; full_name: string; email: string; role: string; role_label: string; blurb: string }[];
  demo_password: string;
  showcase: { campaign_title: string; status: string; teams: number; invested: number | null } | null;
};
type Errors = { email?: string; password?: string; form?: string };

const REMEMBER_KEY = 'pitchfund.lastEmail';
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
    Badge,
    StatusBadge,
    Button,
    Notice,
    Autofocus,
    Checkbox,
    Field,
    Input,
    InputGroup,
    Kbd,
    Avatar,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'grid min-h-dvh lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]' },
  template: `
    <!-- Brand panel -->
    <section class="relative hidden flex-col justify-between overflow-hidden bg-[#162b47] px-12 py-10 text-white lg:flex">
      <div class="flex items-center gap-2.5">
        <span class="inline-flex size-8 items-center justify-center rounded-[var(--r)] bg-white text-[13px] font-bold text-[#162b47]">PF</span>
        <span class="text-[16px] font-semibold tracking-tight">PitchFund</span>
      </div>

      <div class="max-w-[520px]">
        <p class="mb-3 text-[12px] font-semibold uppercase tracking-[0.12em] text-white/55">School of Business and Accounting</p>
        <h1 class="text-[34px] font-semibold leading-[1.15] tracking-tight text-white">The pitch assignment, run as a live funding round.</h1>
        <p class="mt-4 text-[15px] leading-relaxed text-white/75">
          Teams pitch to classmates and invited alumni, who back ideas with virtual dollars. An AI Judge scores each proposal against
          the rubric with quoted evidence, and the lecturer confirms the awards.
        </p>
        <ul class="mt-9 space-y-5">
          @for (p of principles; track p.title) {
            <li class="flex gap-3.5">
              <span class="mt-0.5 inline-flex size-8 shrink-0 items-center justify-center rounded-[var(--r)] border border-white/15 bg-white/5">
                <svg [lucideIcon]="p.icon" class="size-4 text-white/85" aria-hidden="true"></svg>
              </span>
              <span>
                <span class="block text-[14.5px] font-semibold text-white">{{ p.title }}</span>
                <span class="block text-[13.5px] leading-relaxed text-white/65">{{ p.text }}</span>
              </span>
            </li>
          }
        </ul>
      </div>

      <div class="flex items-end justify-between gap-6 border-t border-white/10 pt-5 text-[12.5px] text-white/60">
        @if (demo.data()?.showcase; as showcase) {
          <div class="flex gap-8">
            <div>
              <div class="text-white/45">Open campaign</div>
              <div class="mt-0.5 font-semibold text-white">{{ showcase.campaign_title }}</div>
            </div>
            <div>
              <div class="text-white/45">Teams</div>
              <div class="num mt-0.5 font-semibold text-white">{{ showcase.teams }}</div>
            </div>
            @if (showcase.invested !== null) {
              <div>
                <div class="text-white/45">Invested</div>
                <div class="num mt-0.5 font-semibold text-white">{{ money(showcase.invested) }}</div>
              </div>
            }
          </div>
        } @else {
          <span>Asia Pacific University · Final Year Project</span>
        }
        <span class="hidden xl:block">Virtual dollars only. No real money.</span>
      </div>
    </section>

    <!-- Form -->
    <section class="flex items-center justify-center px-5 py-10 sm:px-10">
      <main id="main" class="w-full max-w-[400px]">
        <div class="mb-8 flex items-center gap-2.5 lg:hidden">
          <span class="inline-flex size-8 items-center justify-center rounded-[var(--r)] bg-primary text-[13px] font-bold text-on-fill">PF</span>
          <span class="text-[16px] font-semibold">PitchFund</span>
        </div>
        <h2 class="text-[24px] font-semibold tracking-tight">Sign in</h2>
        <p class="mt-1 text-[14px] text-fg-muted">Use your university account.</p>

        <form (submit)="submit($event)" novalidate class="mt-7 space-y-4">
          @if (errors().form) {
            <pf-notice tone="danger">{{ errors().form }}</pf-notice>
          }
          <pf-field label="University email" htmlFor="email" [error]="errors().email">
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
                pfAutofocus
              />
            </pf-input-group>
          </pf-field>
          <pf-field label="Password" htmlFor="password" [error]="errors().password">
            <a aside routerLink="/forgot-password" class="text-[12.5px]">Forgot password?</a>
            <pf-input-group trailing>
              <svg leading lucideKeyRound></svg>
              <input
                #passwordInput
                pfInput
                id="password"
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
                class="inline-flex size-8 items-center justify-center rounded-[var(--r)] text-fg-subtle hover:text-fg"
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

        @if (demo.data(); as d) {
          @if (d.accounts.length > 0) {
            <div class="mt-8">
              <div class="mb-3 flex items-center gap-3 text-[12px] font-medium uppercase tracking-[0.08em] text-fg-subtle">
                <span class="h-px flex-1 bg-line"></span>
                Demo accounts
                <span class="h-px flex-1 bg-line"></span>
              </div>
              <ul class="space-y-2">
                @for (a of d.accounts; track a.demo_key) {
                  <li>
                    <button
                      type="button"
                      [disabled]="demoLogin.isPending()"
                      (click)="demoLogin.mutate(a.demo_key)"
                      class="group flex w-full items-center gap-3 rounded-[var(--r-lg)] border border-line bg-surface px-3 py-2.5 text-left shadow-1 transition-colors hover:border-line-strong hover:bg-surface-2 disabled:opacity-60"
                    >
                      <pf-avatar [name]="a.full_name" size="sm" />
                      <span class="min-w-0 flex-1">
                        <span class="flex items-center gap-2">
                          <span class="truncate text-[13.5px] font-semibold">{{ a.full_name }}</span>
                          <pf-badge tone="outline">{{ a.role_label }}</pf-badge>
                        </span>
                        <span class="block truncate text-[12.5px] text-fg-muted">{{ a.blurb }}</span>
                      </span>
                      <svg lucideArrowRight class="size-4 text-fg-subtle transition-transform group-hover:translate-x-0.5" aria-hidden="true"></svg>
                    </button>
                  </li>
                }
              </ul>
              <p class="mt-3 text-[12.5px] text-fg-subtle">
                Demo mode. Each account also signs in on the form with the password <pf-kbd>{{ d.demo_password }}</pf-kbd>.
                @if (d.showcase) {
                  <span class="ml-1 inline-flex align-middle"><pf-status-badge [status]="d.showcase.status" /></span>
                }
              </p>
            </div>
          }
        }

        <p class="mt-10 text-center text-[12px] text-fg-subtle">PitchFund · Asia Pacific University · Final Year Project</p>
      </main>
    </section>
  `,
})
export class LoginPage {
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly passwordInput = viewChild<ElementRef<HTMLInputElement>>('passwordInput');

  /** `?next=` from the address bar (bound by the router). */
  readonly next = input<string | undefined>();

  protected readonly principles = PRINCIPLES;
  protected readonly money = money;
  protected readonly email = signal('');
  protected readonly password = signal('');
  protected readonly remember = signal(true);
  protected readonly showPassword = signal(false);
  protected readonly errors = signal<Errors>({});

  protected readonly demo = injectQuery(() => ({
    queryKey: ['demo-accounts'],
    queryFn: () => this.api.get<DemoAccounts>('/demo/accounts').catch(() => null),
    staleTime: 300_000,
  }));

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

  protected readonly demoLogin = injectMutation(() => ({
    mutationFn: (demo_key: string) => this.api.post('/demo/login', { demo_key }),
    onSuccess: () => this.afterSignIn(),
    onError: (err: Error) => this.errors.set({ form: err.message || 'Sign in failed.' }),
  }));

  constructor() {
    afterNextRender(() => {
      try {
        const saved = localStorage.getItem(REMEMBER_KEY);
        if (saved) {
          this.email.set(saved);
          this.passwordInput()?.nativeElement.focus();
        }
      } catch {
        /* storage unavailable */
      }
    });
    // Already signed in: go home.
    effect(() => {
      const me = this.auth.me.data();
      if (me) void this.router.navigateByUrl(safeNext(this.next()) ?? homeFor(me), { replaceUrl: true });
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
    const fresh = await this.auth.loadSignedInUser();
    await this.router.navigateByUrl(safeNext(this.next()) ?? homeFor(fresh), { replaceUrl: true });
  }
}
