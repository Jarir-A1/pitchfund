import { ChangeDetectionStrategy, Component } from '@angular/core';
import { uid } from './field';

/**
 * The PitchFund mark: a navy tile with three rising bars, the tallest in teal: a pitch gaining
 * backing. The same drawing as public/favicon.svg, so the tab icon and the app match.
 * Size it with a class on the host (e.g. class="size-8").
 */
@Component({
  selector: 'pf-logo-mark',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'inline-block shrink-0', 'aria-hidden': 'true' },
  template: `
    <svg viewBox="0 0 64 64" class="block size-full" focusable="false">
      <defs>
        <linearGradient [attr.id]="tile" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stop-color="#2f5a8f" />
          <stop offset="1" stop-color="#132b49" />
        </linearGradient>
        <linearGradient [attr.id]="lead" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stop-color="#8fe3d2" />
          <stop offset="1" stop-color="#4fb8a6" />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="15" [attr.fill]="'url(#' + tile + ')'" />
      <rect x="0.75" y="0.75" width="62.5" height="62.5" rx="14.5" fill="none" stroke="#ffffff" stroke-opacity="0.16" stroke-width="1.5" />
      <rect x="13" y="35" width="9" height="16" rx="2.5" fill="#ffffff" fill-opacity="0.6" />
      <rect x="27.5" y="26" width="9" height="25" rx="2.5" fill="#ffffff" fill-opacity="0.85" />
      <rect x="42" y="14" width="9" height="37" rx="2.5" [attr.fill]="'url(#' + lead + ')'" />
    </svg>
  `,
})
export class LogoMark {
  // Unique gradient ids: several marks can be on one page.
  protected readonly tile = uid('pf-logo-tile');
  protected readonly lead = uid('pf-logo-lead');
}
