import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { injectMutation } from '@tanstack/angular-query';
import { LucideArrowLeft, LucideMail, LucideMailCheck } from '@lucide/angular';
import { Api } from '../../core/api';
import type { components } from '../../core/api-types';
import { AuthLayout } from '../../features/account/auth-layout';
import { DevLink } from '../../features/account/dev-link';
import { Button } from '../../ui/button';
import { Notice } from '../../ui/feedback';
import { Autofocus, Field, Input, InputGroup } from '../../ui/field';

type MessageOut = components['schemas']['MessageOut'];

@Component({
  selector: 'pf-forgot-password-page',
  imports: [RouterLink, LucideArrowLeft, LucideMail, LucideMailCheck, AuthLayout, DevLink, Button, Notice, Autofocus, Field, Input, InputGroup],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ng-template #back>
      <a routerLink="/login" class="inline-flex items-center gap-1.5"><svg lucideArrowLeft class="size-3.5" aria-hidden="true"></svg> Back to sign in</a>
    </ng-template>
    @if (send.data(); as done) {
      <pf-auth-layout title="Check your email">
        <div class="space-y-4">
          <div class="flex items-start gap-3 rounded-[var(--r-lg)] border border-line bg-surface-2 p-4 text-[13.5px] text-fg-muted">
            <svg lucideMailCheck class="mt-0.5 size-4 shrink-0 text-success" aria-hidden="true"></svg>
            <p>{{ done.message }}</p>
          </div>
          @if (done.dev_link) {
            <pf-dev-link [link]="done.dev_link" />
          }
        </div>
        <div footer>
          <a routerLink="/login" class="inline-flex items-center gap-1.5"><svg lucideArrowLeft class="size-3.5" aria-hidden="true"></svg> Back to sign in</a>
        </div>
      </pf-auth-layout>
    } @else {
      <pf-auth-layout title="Reset your password" subtitle="Enter your email. We will send you a link to choose a new password.">
        <form (submit)="submit($event)" novalidate class="space-y-4">
          @if (error()) {
            <pf-notice tone="danger">{{ error() }}</pf-notice>
          }
          <pf-field label="Email" htmlFor="email">
            <pf-input-group>
              <svg leading lucideMail></svg>
              <input
                pfInput
                id="email"
                type="email"
                inputmode="email"
                autocomplete="email"
                pfAutofocus
                placeholder="you@mail.apu.edu.my"
                [value]="email()"
                (input)="email.set($any($event.target).value); error.set(null)"
              />
            </pf-input-group>
          </pf-field>
          <button pfButton type="submit" size="lg" block [loading]="send.isPending()">
            {{ send.isPending() ? 'Sending' : 'Send reset link' }}
          </button>
        </form>
        <div footer>
          <a routerLink="/login" class="inline-flex items-center gap-1.5"><svg lucideArrowLeft class="size-3.5" aria-hidden="true"></svg> Back to sign in</a>
        </div>
      </pf-auth-layout>
    }
  `,
})
export class ForgotPasswordPage {
  private readonly api = inject(Api);
  protected readonly email = signal('');
  protected readonly error = signal<string | null>(null);

  protected readonly send = injectMutation(() => ({
    mutationFn: () => this.api.post<MessageOut>('/auth/forgot-password', { email: this.email().trim() }),
    onError: (err: Error) => this.error.set(err.message || 'Could not send the link.'),
  }));

  protected submit(e: Event): void {
    e.preventDefault();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(this.email().trim())) {
      this.error.set('Enter the email address of your account.');
      return;
    }
    this.error.set(null);
    this.send.mutate();
  }
}
