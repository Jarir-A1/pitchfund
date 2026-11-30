import { BreakpointObserver } from '@angular/cdk/layout';
import { ChangeDetectionStrategy, Component, ElementRef, Injector, afterNextRender, computed, effect, inject, signal, untracked, viewChild } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { map } from 'rxjs';
import { Router, RouterLink, RouterOutlet } from '@angular/router';
import { LucideChevronRight, LucideDynamicIcon, LucideLock, LucideMenu, LucideMoon, LucideSun, LucideX } from '@lucide/angular';
import { errorMessage } from '../core/api';
import { AuthService, ROLE_LABEL, homeFor } from '../core/auth';
import { money } from '../core/format';
import { injectWallet } from '../core/queries/participant';
import { ThemeService } from '../core/theme';
import { cn } from '../core/utils';
import { StatusBadge } from '../ui/badge';
import { Button, IconButton } from '../ui/button';
import { Notice, Skeleton } from '../ui/feedback';
import { AccountMenu } from './account-menu';
import { isActive, linkParts, navFor, type NavItem } from './nav';
import { ShellState } from './shell-state';

/** Areas each role may open. Everyone may open /profile. */
const AREA_ROLE: Record<string, string> = { admin: 'admin', lecturer: 'lecturer', student: 'student', investor: 'investor' };

/**
 * The signed-in area: sidebar, top bar and the page. Sends anonymous visitors to /login
 * (remembering where they were going) and keeps each role inside its own area. The server
 * enforces every permission anyway; this only avoids showing pages that would fail.
 */
@Component({
  selector: 'pf-app-shell',
  imports: [
    RouterOutlet,
    RouterLink,
    LucideDynamicIcon,
    LucideChevronRight,
    LucideLock,
    LucideMenu,
    LucideMoon,
    LucideSun,
    LucideX,
    StatusBadge,
    Button,
    IconButton,
    Notice,
    Skeleton,
    AccountMenu,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(document:keydown.escape)': 'closeNavFromKeyboard()' },
  template: `
    @if (auth.me.isError() && !me()) {
      <div class="flex min-h-dvh items-center justify-center px-4 py-10">
        <pf-notice tone="danger" title="We could not reach PitchFund" class="w-full max-w-[480px]">
          {{ errorText() }}
          <button action pfButton size="sm" variant="secondary" [loading]="auth.me.isFetching()" (click)="auth.me.refetch()">Try again</button>
        </pf-notice>
      </div>
    } @else if (!me() || wrongArea()) {
      <div class="min-h-dvh lg:grid lg:grid-cols-[var(--sidebar-w)_1fr]" aria-busy="true">
        <div class="hidden border-r border-line bg-surface-2 lg:block"></div>
        <div class="p-8">
          <pf-skeleton class="mb-3 h-6 w-48" />
          <pf-skeleton class="mb-8 h-4 w-96 max-w-full" />
          <div class="grid gap-4 sm:grid-cols-3">
            <pf-skeleton class="h-24" />
            <pf-skeleton class="h-24" />
            <pf-skeleton class="h-24" />
          </div>
        </div>
      </div>
    } @else {
      @let user = me()!;
      <div class="min-h-dvh lg:grid lg:grid-cols-[var(--sidebar-w)_minmax(0,1fr)]">
        <!-- Sidebar: static on desktop, a drawer on small screens -->
        <aside #sidebar id="app-sidebar" [class]="sidebarClass()" [attr.inert]="drawerHidden() ? '' : null" aria-label="Main navigation">
          <div class="flex h-[var(--topbar-h)] items-center gap-2.5 border-b border-line px-4">
            <a [routerLink]="home()" class="flex items-center gap-2.5 no-underline hover:no-underline">
              <span class="inline-flex size-7 items-center justify-center rounded-[var(--r)] bg-primary text-[12px] font-bold tracking-tight text-on-fill">PF</span>
              <span class="leading-tight">
                <span class="block text-[14px] font-semibold text-fg">PitchFund</span>
                <span class="block text-[11.5px] text-fg-subtle">{{ roleLabel[user.user.role] }}</span>
              </span>
            </a>
            <button pfIconButton label="Close navigation" size="sm" class="ml-auto lg:hidden" (click)="closeNav()"><svg lucideX></svg></button>
          </div>

          <nav class="flex-1 overflow-y-auto px-3 py-4">
            @for (group of groups(); track group.title) {
              <div class="mb-5">
                <div class="mb-1.5 px-2 text-[11px] font-semibold uppercase tracking-[0.07em] text-fg-subtle">{{ group.title }}</div>
                <ul class="space-y-0.5">
                  @for (item of group.items; track item.key) {
                    @let active = itemActive(item);
                    @let link = parts(item);
                    <li>
                      <a
                        [routerLink]="link.path"
                        [queryParams]="link.query"
                        [attr.aria-current]="active ? 'page' : null"
                        [class]="active ? activeLink : idleLink"
                      >
                        <svg [lucideIcon]="item.icon" [class]="active ? 'size-4 text-link' : 'size-4 text-fg-subtle group-hover:text-fg-muted'" aria-hidden="true"></svg>
                        <span class="flex-1 truncate">{{ item.label }}</span>
                        @if (item.lockedHint) {
                          <span [title]="item.lockedHint"><svg lucideLock class="size-3.5 text-fg-subtle" [attr.aria-label]="item.lockedHint"></svg></span>
                        }
                      </a>
                    </li>
                  }
                </ul>
              </div>
            }
          </nav>

          @if (membership(); as m) {
            @if (user.user.role !== 'admin') {
              <div class="mx-3 mb-3 rounded-[var(--r-lg)] border border-line bg-surface p-3">
                <div class="flex items-center justify-between gap-2">
                  <pf-status-badge [status]="m.status" />
                  @if (user.memberships.length > 1) {
                    <a [routerLink]="user.user.role === 'lecturer' ? '/lecturer' : '/' + user.user.role" [queryParams]="user.user.role === 'lecturer' ? null : { pick: 1 }" class="text-[12px]">Switch</a>
                  } @else if (user.user.role === 'student') {
                    <a routerLink="/student" [queryParams]="{ join: 1 }" class="text-[12px]">{{ m.team_id ? 'Join another team' : 'Join a team' }}</a>
                  }
                </div>
                <div class="mt-2 line-clamp-2 text-[13px] font-semibold leading-snug text-fg">{{ m.title }}</div>
                @if (m.team_name) {
                  <div class="mt-0.5 text-[12px] text-fg-muted">{{ m.team_name }}</div>
                }
              </div>
            }
          }

          <div class="border-t border-line p-3">
            <pf-account-menu [me]="user" />
          </div>
        </aside>
        @if (navOpen()) {
          <div class="fixed inset-0 z-30 bg-[var(--scrim)] lg:hidden" (click)="closeNav()" aria-hidden="true"></div>
        }

        <div class="flex min-w-0 flex-col">
          <header
            class="no-print sticky top-0 z-20 flex h-[var(--topbar-h)] items-center gap-2 border-b border-line bg-[color-mix(in_srgb,var(--bg)_88%,transparent)] px-3 backdrop-blur sm:px-5"
          >
            <button
              #navButton
              pfIconButton
              label="Open navigation"
              class="lg:hidden"
              aria-controls="app-sidebar"
              [attr.aria-expanded]="navOpen()"
              (click)="openNav()"
            ><svg lucideMenu></svg></button>
            <nav aria-label="Breadcrumb" class="min-w-0 flex-1">
              <ol class="flex min-w-0 items-center gap-1 text-[13.5px]">
                <li class="hidden shrink-0 sm:block">
                  <a [routerLink]="home()" class="text-fg-muted hover:text-fg">{{ roleLabel[user.user.role] }}</a>
                </li>
                @for (c of shell.crumbs(); track $index; let i = $index, last = $last) {
                  <li class="flex min-w-0 items-center gap-1">
                    <svg lucideChevronRight class="hidden size-3.5 shrink-0 text-fg-subtle sm:block" aria-hidden="true"></svg>
                    @if (c.href && !last) {
                      <a [routerLink]="parts(c).path" [queryParams]="parts(c).query" class="truncate text-fg-muted hover:text-fg">{{ c.label }}</a>
                    } @else {
                      <span class="truncate font-medium text-fg" [attr.aria-current]="last ? 'page' : null">{{ c.label }}</span>
                    }
                  </li>
                }
              </ol>
            </nav>
            @if (showWallet() && wallet.data(); as w) {
              <a
                [routerLink]="user.user.role === 'student' ? '/student/c/' + cid() + '/wallet' : '/investor/c/' + cid() + '/portfolio'"
                class="hidden items-center gap-1.5 rounded-[var(--r)] border border-funding-line bg-funding-soft px-2.5 py-1 text-[12.5px] font-semibold text-funding no-underline hover:no-underline sm:inline-flex"
                title="Virtual dollars you can still invest"
              >
                <span class="num">{{ money(w.balance) }}</span>
                <span class="font-normal text-fg-muted">left</span>
              </a>
            }
            <button pfIconButton [label]="theme.resolved() === 'dark' ? 'Use light theme' : 'Use dark theme'" (click)="theme.toggle()">
              @if (theme.resolved() === 'dark') {
                <svg lucideSun></svg>
              } @else {
                <svg lucideMoon></svg>
              }
            </button>
            <pf-account-menu [me]="user" compact />
          </header>
          <main id="main" tabindex="-1" class="mx-auto w-full max-w-[var(--content-wide)] flex-1 px-4 pb-16 pt-6 focus:outline-none sm:px-6 lg:px-8">
            <router-outlet />
          </main>
        </div>
      </div>
    }
  `,
})
export class AppShell {
  protected readonly auth = inject(AuthService);
  protected readonly shell = inject(ShellState);
  protected readonly theme = inject(ThemeService);
  private readonly router = inject(Router);

  protected readonly roleLabel = ROLE_LABEL;
  protected readonly money = money;
  protected readonly me = this.auth.me.data;
  protected readonly navOpen = signal(false);
  // read: ElementRef, because the ref sits on the IconButton component, not a plain element.
  private readonly navButton = viewChild('navButton', { read: ElementRef<HTMLButtonElement> });

  private readonly sidebar = viewChild<ElementRef<HTMLElement>>('sidebar');
  private readonly injector = inject(Injector);

  /** True from the lg breakpoint up, where the sidebar is always visible and never a drawer. */
  private readonly desktop = (() => {
    const query = '(min-width: 1024px)';
    const bp = inject(BreakpointObserver);
    return toSignal(bp.observe(query).pipe(map((state) => state.matches)), { initialValue: bp.isMatched(query) });
  })();

  /**
   * The closed drawer is only moved off screen with a CSS transform, so its links would still be
   * reachable with Tab. `inert` removes it from the tab order and the accessibility tree, but only
   * below lg: on desktop the same element is the visible sidebar.
   */
  protected readonly drawerHidden = computed(() => !this.desktop() && !this.navOpen());

  protected openNav(): void {
    this.navOpen.set(true);
    // Wait for the render that removes `inert`: an inert element cannot take focus.
    afterNextRender(() => this.sidebar()?.nativeElement.querySelector<HTMLElement>('a[href]')?.focus(), { injector: this.injector });
  }

  /** Closes the drawer and puts the focus back on the button that opened it. */
  protected closeNav(): void {
    if (!this.navOpen()) return;
    this.navOpen.set(false);
    this.navButton()?.nativeElement.focus();
  }

  /** Escape closes the phone navigation drawer. */
  protected closeNavFromKeyboard(): void {
    this.closeNav();
  }

  protected readonly area = computed(() => this.shell.pathname().split('/')[1] ?? '');
  protected readonly wrongArea = computed(() => {
    const me = this.me();
    const role = AREA_ROLE[this.area()];
    return !!me && role !== undefined && role !== me.user.role;
  });
  protected readonly home = computed(() => homeFor(this.me()));
  protected readonly cid = computed(() => this.shell.activeCampaignId(this.me()));
  protected readonly membership = computed(() => this.me()?.memberships.find((m) => m.campaign_id === this.cid()) ?? null);
  protected readonly groups = computed(() => {
    const me = this.me();
    return me ? navFor(me.user.role, this.cid(), this.membership()?.status) : [];
  });
  protected readonly showWallet = computed(() => {
    const role = this.me()?.user.role;
    return (role === 'student' || role === 'investor') && !!this.cid();
  });
  protected readonly wallet = injectWallet(this.cid, this.showWallet);
  protected readonly errorText = computed(() => errorMessage(this.auth.me.error()));

  protected readonly activeLink =
    'group flex h-9 items-center gap-2.5 rounded-[var(--r)] px-2 text-[13.5px] font-medium no-underline hover:no-underline bg-surface text-fg shadow-1 ring-1 ring-line';
  protected readonly idleLink =
    'group flex h-9 items-center gap-2.5 rounded-[var(--r)] px-2 text-[13.5px] font-medium no-underline hover:no-underline text-fg-muted hover:bg-surface-3 hover:text-fg';
  protected readonly sidebarClass = computed(() =>
    cn(
      'fixed inset-y-0 left-0 z-40 flex w-[var(--sidebar-w)] flex-col border-r border-line bg-surface-2 transition-transform duration-200 lg:sticky lg:top-0 lg:h-dvh lg:translate-x-0',
      this.navOpen() ? 'translate-x-0 shadow-pop' : '-translate-x-full',
    ),
  );

  constructor() {
    // Close the mobile navigation after every page change.
    effect(() => {
      this.shell.pathname();
      untracked(() => this.navOpen.set(false));
    });
    // Nobody signed in (session expired, signed out elsewhere) or the wrong area: move on.
    effect(() => {
      const me = this.me();
      const loading = this.auth.me.isPending();
      const wrong = this.wrongArea();
      // While the person changes, the code doing the switch decides where to go.
      const switching = this.auth.switching();
      untracked(() => {
        if (loading || switching || this.auth.me.isError()) return;
        if (me === null) {
          // Keep the query too (for example ?tab=teams), so sign-in returns to the same view.
          void this.router.navigate(['/login'], { queryParams: { next: this.router.url }, replaceUrl: true });
        } else if (me && wrong) {
          void this.router.navigateByUrl(homeFor(me), { replaceUrl: true });
        }
      });
    });
  }

  protected itemActive(item: NavItem): boolean {
    return isActive(item, this.shell.pathname());
  }

  protected parts(item: { href?: string }): ReturnType<typeof linkParts> {
    return linkParts(item.href ?? '/');
  }
}
