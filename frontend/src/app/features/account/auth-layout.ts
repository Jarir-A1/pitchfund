import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { LogoMark } from '../../ui/logo';
import { AuthBrand } from './auth-brand';

/** Two-column page frame shared by sign-up, reset, invite and verification pages. Optional `footer` slot. */
@Component({
  selector: 'pf-auth-layout',
  imports: [AuthBrand, LogoMark],
  changeDetection: ChangeDetectionStrategy.OnPush,
  // A large glass card over the ambient backdrop (".pf-auth" strengthens it, styles.css).
  host: { class: 'pf-auth flex min-h-dvh items-center justify-center px-3 py-6 sm:px-6 sm:py-10 lg:py-4' },
  template: `
    <div class="glass-strong grid w-full max-w-[1120px] overflow-hidden rounded-[28px] lg:min-h-[min(740px,calc(100dvh-2rem))] lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
    <pf-auth-brand [linkHome]="true" />

    <section class="flex items-center justify-center px-5 py-10 sm:px-12">
      <main id="main" class="w-full max-w-[400px]">
        <div class="mb-8 flex items-center gap-2.5 lg:hidden">
          <pf-logo-mark class="size-8" />
          <span class="text-[16px] font-semibold">PitchFund</span>
        </div>
        <h1 class="text-[24px] font-semibold tracking-tight">{{ title() }}</h1>
        @if (subtitle()) {
          <p class="mt-1 text-[14px] text-fg-muted">{{ subtitle() }}</p>
        }
        <div class="mt-7"><ng-content /></div>
        <div class="mt-6 text-center text-[13.5px] text-fg-muted empty:hidden"><ng-content select="[footer]" /></div>
        <p class="mt-10 text-center text-[12px] text-fg-subtle">PitchFund · Asia Pacific University · Final Year Project</p>
      </main>
    </section>
    </div>
  `,
})
export class AuthLayout {
  readonly title = input.required<string>();
  readonly subtitle = input<string | null | undefined>();
}
