import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { QueryClient, injectMutation } from '@tanstack/angular-query';
import { LucideCircleCheck } from '@lucide/angular';
import { Api } from '../../core/api';
import type { components } from '../../core/api-types';
import { AuthService, ME_KEY, homeFor } from '../../core/auth';
import { AuthLayout } from '../../features/account/auth-layout';
import { Button } from '../../ui/button';
import { Notice, Spinner } from '../../ui/feedback';

type VerifyOut = components['schemas']['VerifyEmailOut'];

@Component({
  selector: 'pf-verify-email-page',
  imports: [RouterLink, AuthLayout, Button, Notice, Spinner],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-auth-layout title="Confirm your email">
      <div aria-live="polite">
        @if (verify.isPending() || verify.isIdle()) {
          <div class="flex items-center gap-3 text-[14px] text-fg-muted"><pf-spinner /> Checking your link.</div>
        } @else if (verify.isError()) {
          <div class="space-y-4">
            <pf-notice tone="danger" title="This link did not work.">
              {{ verify.error()?.message || 'The link may have expired or been used already.' }}
            </pf-notice>
            <p class="text-[13.5px] text-fg-muted">Sign in and ask for a new link, or create the account again if you have not signed in before.</p>
            <a pfButton block routerLink="/login">Go to sign in</a>
          </div>
        } @else {
          <div class="space-y-4">
            <pf-notice tone="success" [icon]="checkIcon" [title]="verify.data()?.already_verified ? 'Already confirmed.' : 'Email confirmed.'">
              {{ verify.data()?.email }} is verified. You can now join your team with its code.
            </pf-notice>
            <a pfButton size="lg" block [routerLink]="me() ? home() : '/login'">{{ me() ? 'Continue to PitchFund' : 'Sign in' }}</a>
          </div>
        }
      </div>
    </pf-auth-layout>
  `,
})
export class VerifyEmailPage {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly auth = inject(AuthService);

  readonly token = input.required<string>();
  protected readonly checkIcon = LucideCircleCheck;
  protected readonly me = this.auth.me.data;
  protected home(): string {
    return homeFor(this.me());
  }

  protected readonly verify = injectMutation(() => ({
    mutationFn: () => this.api.post<VerifyOut>('/auth/verify-email', { token: this.token() }),
    onSuccess: () => this.qc.invalidateQueries({ queryKey: ME_KEY }),
  }));

  ngOnInit(): void {
    this.verify.mutate();
  }
}
