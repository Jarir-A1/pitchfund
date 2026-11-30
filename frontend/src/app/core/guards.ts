import { inject } from '@angular/core';
import { CanMatchFn, Router } from '@angular/router';
import { AuthService, homeFor, type Role } from './auth';

/**
 * Route-level role check, used as `canMatch` so the page's code chunk is never downloaded for
 * the wrong role (a student typing /admin gets no admin chunk at all). The server still enforces
 * every permission; this only saves the download and avoids a flash of a page that would fail.
 *
 * - Nobody signed in: go to /login and remember the wanted address (`?next=`, same shape as the
 *   app shell uses), so sign-in returns here.
 * - Signed in with another role: go to that role's own home, like the shell does.
 * - Role known to match, or the identity cannot be loaded (network down): let the route match;
 *   the shell shows its "try again" notice in the second case.
 *
 * Pass no roles to only require a signed-in person (the profile page).
 */
export function roleGuard(...roles: Role[]): CanMatchFn {
  return async () => {
    const auth = inject(AuthService);
    const router = inject(Router);
    let me;
    try {
      me = await auth.ensureLoaded();
    } catch {
      return true;
    }
    if (!me) {
      const wanted = router.getCurrentNavigation()?.extractedUrl.toString() ?? '/';
      return router.createUrlTree(['/login'], { queryParams: { next: wanted } });
    }
    if (roles.length === 0 || roles.includes(me.user.role)) return true;
    return router.parseUrl(homeFor(me));
  };
}
