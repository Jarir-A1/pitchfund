import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { ThemeService } from './core/theme';
import { mountToaster } from './ui/toaster';

/** Root component: the skip link and the routed page (notices are mounted under <body>). */
@Component({
  selector: 'pf-root',
  imports: [RouterOutlet],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <a href="#main" class="skip-link" (click)="skipToMain($event)">Skip to content</a>
    <router-outlet />
  `,
})
export class App {
  // Created at start-up so the theme follows the OS setting and other tabs from the first page.
  private readonly theme = inject(ThemeService);

  constructor() {
    // The notices layer lives under <body>, outside <pf-root>, so dialogs never cover or hide it.
    mountToaster();
  }

  /**
   * With <base href="/"> a plain "#main" link points at "/#main" and would reload the home
   * page, so the link moves the focus itself.
   */
  protected skipToMain(event: Event): void {
    const main = document.getElementById('main');
    if (!main) return;
    event.preventDefault();
    if (!main.hasAttribute('tabindex')) main.setAttribute('tabindex', '-1');
    main.focus();
    main.scrollIntoView({ block: 'start' });
  }
}
