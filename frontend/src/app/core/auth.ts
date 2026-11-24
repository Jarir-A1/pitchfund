import { Injectable, Injector, afterNextRender, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { QueryClient, injectQuery } from '@tanstack/angular-query';
import { Api, ApiError } from './api';

export type Role = 'admin' | 'lecturer' | 'student' | 'investor';

export type Membership = {
  campaign_id: string;
  title: string;
  status: string;
  role: string;
  team_id?: string | null;
  team_name?: string | null;
  owner_name?: string | null;
};

export type Me = {
  user: {
    id: string;
    email: string;
    full_name: string;
    role: Role;
    investor_type?: string | null;
    email_verified?: boolean;
    created_at?: string;
  };
  memberships: Membership[];
  demo_mode: boolean;
  impersonating?: boolean;
};

export const ME_KEY = ['me'] as const;

export const ROLE_LABEL: Record<Role, string> = {
  admin: 'Administrator',
  lecturer: 'Lecturer',
  student: 'Student team',
  investor: 'Investor',
};

/** Where each role lands after signing in. */
export function homeFor(me: Me | null | undefined): string {
  if (!me) return '/login';
  const first = me.memberships.find((m) => m.status !== 'archived') ?? me.memberships[0];
  switch (me.user.role) {
    case 'admin':
      return '/admin';
    case 'lecturer':
      return '/lecturer';
    case 'student': {
      // Only a campaign where the student is in a team has a room to open.
      const room = me.memberships.find((m) => m.status !== 'archived' && !!m.team_id);
      return room ? `/student/c/${room.campaign_id}/room` : '/student';
    }
    case 'investor':
      return first ? `/investor/c/${first.campaign_id}/browse` : '/investor';
    default:
      return '/login';
  }
}

/**
 * A `?next=` value that is safe to redirect to: a path on this site, or null.
 * Rejects full URLs and protocol-relative ones such as "//evil.example" or "/\evil.example".
 */
export function safeNext(raw: string | null | undefined): string | null {
  if (!raw || typeof window === 'undefined') return null;
  if (!raw.startsWith('/') || raw[1] === '/' || raw[1] === '\\') return null;
  try {
    return new URL(raw, window.location.origin).origin === window.location.origin ? raw : null;
  } catch {
    return null;
  }
}

/** The signed-in user, shared by the whole app. `me.data()` is null when nobody is signed in. */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly router = inject(Router);
  private readonly injector = inject(Injector);

  readonly me = injectQuery(() => ({
    queryKey: ME_KEY,
    queryFn: () => this.fetchMe(),
    staleTime: 60_000,
  }));

  /** Resolves once the first "who is signed in" answer is known (used by route guards). */
  async ensureLoaded(): Promise<Me | null> {
    const cached = this.qc.getQueryData<Me | null>(ME_KEY);
    if (cached !== undefined) return cached;
    return this.qc.fetchQuery({ queryKey: ME_KEY, queryFn: () => this.fetchMe(), staleTime: 60_000 });
  }

  /**
   * True while the signed-in person changes and the app moves to their page. The shell does
   * not redirect during that moment, so it cannot race the navigation chosen by the caller.
   */
  readonly switching = signal(false);

  /**
   * Call after the signed-in identity changes (sign in, demo switch, accepted invite,
   * password reset). Loads the new user with a direct request (`fetchQuery` would hand back
   * the cached "nobody signed in"), forgets what was cached for the previous visitor, then
   * goes to `target(newUser)`.
   */
  async switchTo(target: (me: Me | null) => string): Promise<Me | null> {
    this.switching.set(true);
    try {
      const fresh = await this.fetchMe();
      await this.forgetPreviousVisitor();
      this.qc.setQueryData(ME_KEY, fresh);
      await this.router.navigateByUrl(target(fresh), { replaceUrl: true });
      return fresh;
    } finally {
      this.afterSwitch();
    }
  }

  async signOut(): Promise<void> {
    this.switching.set(true);
    try {
      await this.api.post('/auth/logout');
    } finally {
      await this.forgetPreviousVisitor();
      this.qc.setQueryData(ME_KEY, null);
      await this.router.navigateByUrl('/login', { replaceUrl: true });
      this.afterSwitch();
    }
  }

  /**
   * Empties every cached answer except "who is signed in", without asking the server again:
   * a request made now would still go out for the page of the previous visitor (and fail, or
   * show their data). `queryClient.clear()` cannot be used either: queries on screen keep their
   * observers attached to a removed entry and would never update again. So unwatched queries
   * are removed and watched ones are reset in place.
   */
  private async forgetPreviousVisitor(): Promise<void> {
    const notMe = (q: { queryKey: readonly unknown[] }) => q.queryKey[0] !== ME_KEY[0];
    await this.qc.cancelQueries({ predicate: notMe });
    this.qc.removeQueries({ predicate: (q) => notMe(q) && q.getObserversCount() === 0 });
    for (const q of this.qc.getQueryCache().findAll({ predicate: notMe })) q.reset();
  }

  /**
   * The new page is on screen: load what it (and the shell) shows, for the new visitor. Waits
   * for the next render, because only then do the shell's queries know who is signed in (a
   * student's wallet query, for example, is switched off for a lecturer).
   */
  private afterSwitch(): void {
    this.switching.set(false);
    afterNextRender(
      () => {
        void this.qc
          .refetchQueries({ type: 'active', predicate: (q) => q.queryKey[0] !== ME_KEY[0] }, { cancelRefetch: false })
          .catch(() => undefined);
      },
      { injector: this.injector },
    );
  }

  private async fetchMe(): Promise<Me | null> {
    try {
      return await this.api.get<Me>('/auth/me');
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return null;
      throw err;
    }
  }
}
