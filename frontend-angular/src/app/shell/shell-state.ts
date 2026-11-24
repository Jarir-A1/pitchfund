import { DestroyRef, Injectable, computed, effect, inject, signal, untracked } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { ActivatedRouteSnapshot, NavigationEnd, Router } from '@angular/router';
import { filter, map } from 'rxjs';
import type { Me } from '../core/auth';

export type Crumb = { label: string; href?: string };

const LAST_CAMPAIGN_KEY = 'pitchfund.lastCampaign';

/** Every route parameter on the active route chain (cid, id, tid, teamId, token). */
function collectParams(snapshot: ActivatedRouteSnapshot): Record<string, string> {
  let params: Record<string, string> = {};
  let node: ActivatedRouteSnapshot | null = snapshot;
  while (node) {
    params = { ...params, ...node.params };
    node = node.firstChild;
  }
  return params;
}

/**
 * Shared state of the signed-in shell: the current path and route parameters, the
 * breadcrumb trail that pages declare, and the campaign the sidebar is "in".
 */
@Injectable({ providedIn: 'root' })
export class ShellState {
  private readonly router = inject(Router);

  private readonly nav = toSignal(
    this.router.events.pipe(
      filter((e): e is NavigationEnd => e instanceof NavigationEnd),
      map(() => ({ url: this.router.url, params: collectParams(this.router.routerState.snapshot.root) })),
    ),
    { initialValue: { url: this.router.url, params: collectParams(this.router.routerState.snapshot.root) } },
  );

  /** The path without query string or fragment, like Next's usePathname(). */
  readonly pathname = computed(() => this.nav().url.split(/[?#]/)[0] || '/');
  readonly params = computed(() => this.nav().params);

  readonly crumbs = signal<Crumb[]>([]);

  private readonly remembered = signal<string | null>(this.readRemembered());

  /** The campaign id in the URL (participant /c/:cid or lecturer /campaigns/:id). */
  readonly campaignInUrl = computed(() => {
    const p = this.params();
    const fromUrl = p['cid'] ?? (this.pathname().startsWith('/lecturer/campaigns/') ? p['id'] : undefined) ?? null;
    return fromUrl && fromUrl !== 'new' ? fromUrl : null;
  });

  constructor() {
    effect(() => {
      const id = this.campaignInUrl();
      if (!id) return;
      untracked(() => {
        try {
          localStorage.setItem(LAST_CAMPAIGN_KEY, id);
        } catch {
          /* ignore */
        }
        this.remembered.set(id);
      });
    });
  }

  /**
   * Which campaign the shell is "in": the one in the URL, else the last one visited,
   * else the user's first live membership. Lets the sidebar link to campaign pages.
   */
  activeCampaignId(me: Me | null | undefined): string | null {
    const fromUrl = this.campaignInUrl();
    if (fromUrl) return fromUrl;
    const ids = new Set((me?.memberships ?? []).map((m) => m.campaign_id));
    const remembered = this.remembered();
    if (remembered && ids.has(remembered)) return remembered;
    const live = me?.memberships.find((m) => ['open', 'funding', 'locked', 'review'].includes(m.status));
    return live?.campaign_id ?? me?.memberships[0]?.campaign_id ?? null;
  }

  private readRemembered(): string | null {
    try {
      return localStorage.getItem(LAST_CAMPAIGN_KEY);
    } catch {
      return null;
    }
  }
}

/**
 * Pages declare their breadcrumb trail; the top bar renders it and the role's home is
 * prepended automatically. Call from a component field initialiser:
 *   private readonly crumbs = injectCrumbs(() => [{ label: 'Campaigns', href: '/lecturer' }, { label: this.title() }]);
 */
export function injectCrumbs(items: () => Crumb[]): void {
  const shell = inject(ShellState);
  effect(() => {
    const next = items();
    untracked(() => shell.crumbs.set(next));
  });
  inject(DestroyRef).onDestroy(() => shell.crumbs.set([]));
}
