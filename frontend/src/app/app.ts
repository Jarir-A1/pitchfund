import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { ThemeService } from './core/theme';
import { Toaster } from './ui/toaster';

/** Root component: the routed page plus the notices layer. */
@Component({
  selector: 'pf-root',
  imports: [RouterOutlet, Toaster],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<router-outlet /><pf-toaster />`,
})
export class App {
  // Created at start-up so the theme follows the OS setting and other tabs from the first page.
  private readonly theme = inject(ThemeService);
}
