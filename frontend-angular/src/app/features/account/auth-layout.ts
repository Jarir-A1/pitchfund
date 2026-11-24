import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LucideDynamicIcon, LucideListChecks, LucideScale, LucideShieldCheck } from '@lucide/angular';

export const PRINCIPLES = [
  {
    icon: LucideListChecks,
    title: 'A Coach that only hints',
    text: 'Reads the draft against the rubric and names what is missing. It never writes the work.',
  },
  {
    icon: LucideScale,
    title: 'A Judge that shows its evidence',
    text: "Every score quotes the rubric line and the passage in the team's own proposal.",
  },
  {
    icon: LucideShieldCheck,
    title: 'A lecturer confirms the result',
    text: 'The AI ranking is a proposal. Nothing is published until a person agrees with it.',
  },
];

/** Two-column page frame shared by sign-up, reset, invite and verification pages. Optional `footer` slot. */
@Component({
  selector: 'pf-auth-layout',
  imports: [RouterLink, LucideDynamicIcon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'grid min-h-dvh lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]' },
  template: `
    <section class="relative hidden flex-col justify-between overflow-hidden bg-[#162b47] px-12 py-10 text-white lg:flex">
      <a routerLink="/login" class="flex items-center gap-2.5 text-white no-underline hover:no-underline">
        <span class="inline-flex size-8 items-center justify-center rounded-[var(--r)] bg-white text-[13px] font-bold text-[#162b47]">PF</span>
        <span class="text-[16px] font-semibold tracking-tight">PitchFund</span>
      </a>
      <div class="max-w-[520px]">
        <p class="mb-3 text-[12px] font-semibold uppercase tracking-[0.12em] text-white/55">School of Business and Accounting</p>
        <p class="text-[30px] font-semibold leading-[1.2] tracking-tight text-white">The pitch assignment, run as a live funding round.</p>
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
      <div class="flex justify-between border-t border-white/10 pt-5 text-[12.5px] text-white/60">
        <span>Asia Pacific University · Final Year Project</span>
        <span>Virtual dollars only. No real money.</span>
      </div>
    </section>

    <section class="flex items-center justify-center px-5 py-10 sm:px-10">
      <main id="main" class="w-full max-w-[400px]">
        <div class="mb-8 flex items-center gap-2.5 lg:hidden">
          <span class="inline-flex size-8 items-center justify-center rounded-[var(--r)] bg-primary text-[13px] font-bold text-on-fill">PF</span>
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
  `,
})
export class AuthLayout {
  readonly title = input.required<string>();
  readonly subtitle = input<string | null | undefined>();
  protected readonly principles = PRINCIPLES;
}
