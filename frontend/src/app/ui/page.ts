import { ChangeDetectionStrategy, Component, booleanAttribute, input } from '@angular/core';

/**
 * Top of every page: badges (`eyebrow` slot), one real <h1>, a sentence of context
 * (`description` input or slot) and primary actions (`actions` slot).
 */
@Component({
  selector: 'pf-page-header',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'mb-6 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between' },
  template: `
    <div class="min-w-0">
      <div class="mb-2 flex flex-wrap items-center gap-1.5 empty:hidden"><ng-content select="[eyebrow]" /></div>
      <h1 class="text-[22px] font-semibold tracking-tight sm:text-[24px]">{{ title() }}<ng-content select="[titleExtra]" /></h1>
      @if (description()) {
        <p class="mt-1.5 max-w-[72ch] text-[14px] leading-relaxed text-fg-muted">{{ description() }}</p>
      }
      <div class="mt-1.5 max-w-[72ch] text-[14px] leading-relaxed text-fg-muted empty:hidden"><ng-content select="[description]" /></div>
    </div>
    <div class="flex shrink-0 flex-wrap items-center gap-2 empty:hidden"><ng-content select="[actions]" /></div>
  `,
})
export class PageHeader {
  readonly title = input<string>('');
  readonly description = input<string | null | undefined>();
}

@Component({
  selector: 'pf-section-header',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'mb-3 flex items-end justify-between gap-3' },
  template: `
    <div>
      <h2 class="text-[15px] font-semibold">{{ title() }}</h2>
      @if (description()) {
        <p class="mt-0.5 text-[13px] text-fg-muted">{{ description() }}</p>
      }
      <div class="mt-0.5 text-[13px] text-fg-muted empty:hidden"><ng-content select="[description]" /></div>
    </div>
    <ng-content select="[actions]" />
  `,
})
export class SectionHeader {
  readonly title = input.required<string>();
  readonly description = input<string | null | undefined>();
}

/** Two-column layout used by detail pages: a main column (`main` slot) and a narrower `aside`. */
@Component({
  selector: 'pf-split',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(300px,380px)]' },
  template: `
    <div [class]="reverseOnMobile() ? 'min-w-0 space-y-5 order-2 lg:order-none' : 'min-w-0 space-y-5'">
      <ng-content select="[main]" />
    </div>
    <div class="min-w-0 space-y-5"><ng-content select="[aside]" /></div>
  `,
})
export class Split {
  readonly reverseOnMobile = input(false, { transform: booleanAttribute });
}
