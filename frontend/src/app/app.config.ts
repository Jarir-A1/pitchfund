import { provideHttpClient, withFetch, withInterceptors } from '@angular/common/http';
import { OVERLAY_DEFAULT_CONFIG } from '@angular/cdk/overlay';
import { ApplicationConfig, provideBrowserGlobalErrorListeners, provideZonelessChangeDetection } from '@angular/core';
import {
  ActivatedRouteSnapshot,
  TitleStrategy,
  provideRouter,
  withComponentInputBinding,
  withInMemoryScrolling,
  withRouterConfig,
  withViewTransitions,
  type ViewTransitionInfo,
} from '@angular/router';
import { QueryClient, provideTanStackQuery } from '@tanstack/angular-query';
import { ApiError, apiInterceptor } from './core/api';
import { applyGenie } from './core/genie';
import { PitchFundTitle, routes } from './app.routes';

function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 15_000,
        refetchOnWindowFocus: true,
        retry: (count, error) => {
          // Never retry permission or validation problems; retry network blips twice.
          if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
          return count < 2;
        },
      },
      mutations: { retry: false },
    },
  });
}

/** The deepest active route: the page itself. */
function leaf(snapshot: ActivatedRouteSnapshot): ActivatedRouteSnapshot {
  let node = snapshot;
  while (node.firstChild) node = node.firstChild;
  return node;
}

/**
 * Page changes fade and slide gently (styles.css, view-transition "pf-main"). Staying on the same
 * page (a tab or filter in the query string) plays no animation ("pf-vt-instant"), so switching
 * tabs stays instant. (Skipping the transition instead would log an AbortError in development.)
 */
function onViewTransitionCreated({ transition, from, to }: ViewTransitionInfo): void {
  const a = leaf(from);
  const b = leaf(to);
  const samePage = a.routeConfig === b.routeConfig && JSON.stringify(a.params) === JSON.stringify(b.params);
  if (samePage) {
    const root = document.documentElement;
    root.classList.add('pf-vt-instant');
    transition.finished.finally(() => root.classList.remove('pf-vt-instant')).catch(() => undefined);
    return;
  }
  // The router scrolls to the top after every navigation (scrollPositionRestoration 'top'). Doing
  // it as soon as the new page is in the DOM means the animated snapshot is taken at its final
  // position, so it never slides under the floating top bar. A page opened from the sidebar
  // then grows out of the clicked link (core/genie.ts).
  transition.updateCallbackDone
    .then(() => {
      if (!location.hash) window.scrollTo(0, 0);
      const cleanup = applyGenie();
      if (cleanup) transition.finished.finally(cleanup).catch(() => undefined);
    })
    .catch(() => undefined);
}

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideZonelessChangeDetection(),
    provideHttpClient(withFetch(), withInterceptors([apiInterceptor])),
    provideRouter(
      routes,
      withComponentInputBinding(),
      withInMemoryScrolling({ scrollPositionRestoration: 'top', anchorScrolling: 'enabled' }),
      withRouterConfig({ paramsInheritanceStrategy: 'always' }),
      withViewTransitions({ skipInitialTransition: true, onViewTransitionCreated }),
    ),
    { provide: TitleStrategy, useClass: PitchFundTitle },
    provideTanStackQuery(createQueryClient),
    // CDK 22 opens overlays in the browser's top layer (popover) by default, which ignores
    // z-index: toasts could never show above a dialog. Plain fixed overlays keep the stacking
    // order in styles.css (overlays 60, notices 70).
    { provide: OVERLAY_DEFAULT_CONFIG, useValue: { usePopover: false } },
  ],
};
