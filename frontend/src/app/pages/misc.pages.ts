import { ChangeDetectionStrategy, Component, effect, inject } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { AuthService, homeFor } from '../core/auth';
import { Button } from '../ui/button';
import { Spinner } from '../ui/feedback';

/** "/" sends people to their own home page, or to sign in. */
@Component({
  selector: 'pf-index-page',
  imports: [Spinner],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex min-h-dvh items-center justify-center text-fg-muted' },
  template: `<pf-spinner [size]="20" />`,
})
export class IndexPage {
  constructor() {
    const auth = inject(AuthService);
    const router = inject(Router);
    effect(() => {
      if (auth.me.isPending()) return;
      void router.navigateByUrl(homeFor(auth.me.data()), { replaceUrl: true });
    });
  }
}

@Component({
  selector: 'pf-not-found-page',
  imports: [RouterLink, Button],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'pf-auth flex min-h-dvh items-center justify-center px-4' },
  template: `
    <main id="main" class="glass-strong w-full max-w-[460px] rounded-[24px] px-6 py-10 text-center sm:px-10">
      <p class="text-[13px] font-semibold uppercase tracking-[0.08em] text-fg-subtle">404</p>
      <h1 class="mt-2 text-[24px] font-semibold tracking-tight">This page does not exist</h1>
      <p class="mt-2 text-[14px] text-fg-muted">The link may be old or mistyped. Go back to your home page to carry on.</p>
      <a pfButton class="mt-6" routerLink="/">Go to my home page</a>
    </main>
  `,
})
export class NotFoundPage {}
