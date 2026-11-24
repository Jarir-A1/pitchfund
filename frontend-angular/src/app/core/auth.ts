import { Injectable, inject } from '@angular/core';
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
   * Call after the signed-in identity changes (sign in, demo switch, accepted invite,
   * password reset). Drops everything cached for the previous visitor, then loads the new
   * user with a direct request: `fetchQuery` would hand back the cached "nobody signed in".
   */
  async loadSignedInUser(): Promise<Me | null> {
    this.qc.clear();
    const fresh = await this.fetchMe();
    this.qc.setQueryData(ME_KEY, fresh);
    return fresh;
  }

  async signOut(): Promise<void> {
    try {
      await this.api.post('/auth/logout');
    } finally {
      this.qc.clear();
      this.qc.setQueryData(ME_KEY, null);
      await this.router.navigateByUrl('/login', { replaceUrl: true });
    }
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
