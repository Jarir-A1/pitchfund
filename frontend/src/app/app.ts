import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { ThemeService } from './core/theme';
import { Toaster } from './ui/toaster';

/** Root component: the skip link, the routed page and the notices layer. */
@Component({
  selector: 'pf-root',
  imports: [RouterOutlet, Toaster],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <a href="#main" class="skip-link" (click)="skipToMain($event)">Skip to content</a>
    <router-outlet />
    <pf-toaster />
  `,
})
export class App {
  // Created at start-up so the theme follows the OS setting and other tabs from the first page.
  private readonly theme = inject(ThemeService);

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
