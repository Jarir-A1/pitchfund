import { CdkMenuTrigger } from '@angular/cdk/menu';
import { ChangeDetectionStrategy, Component, booleanAttribute, inject, input } from '@angular/core';
import { Router } from '@angular/router';
import { LucideEllipsis, LucideLogOut, LucideMoon, LucideSun, LucideUserRound } from '@lucide/angular';
import { AuthService, type Me } from '../core/auth';
import { ThemeService } from '../core/theme';
import { Avatar } from '../ui/identity';
import { MENU, MENU_ALIGN_END, MENU_ALIGN_START } from '../ui/menu';

/** The signed-in person's menu: profile, theme and sign out. */
@Component({
  selector: 'pf-account-menu',
  imports: [CdkMenuTrigger, ...MENU, Avatar, LucideEllipsis, LucideLogOut, LucideMoon, LucideSun, LucideUserRound],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @if (compact()) {
      <button
        type="button"
        aria-label="Account menu"
        class="pf-press ml-1 rounded-full ring-offset-2 ring-offset-bg hover:shadow-[0_0_0_3px_var(--glass-hover)] focus-visible:ring-2 focus-visible:ring-focus focus-visible:outline-none"
        [cdkMenuTriggerFor]="menu"
        [cdkMenuPosition]="alignEnd"
      >
        <pf-avatar [name]="me().user.full_name" size="sm" />
      </button>
    } @else {
      <button
        type="button"
        class="pf-press flex w-full items-center gap-2.5 rounded-[14px] p-1.5 text-left hover:bg-[var(--glass-hover)]"
        [cdkMenuTriggerFor]="menu"
        [cdkMenuPosition]="alignStart"
      >
        <pf-avatar [name]="me().user.full_name" size="sm" />
        <span class="min-w-0 flex-1">
          <span class="block truncate text-[13px] font-semibold text-fg">{{ me().user.full_name }}</span>
          <span class="block truncate text-[12px] text-fg-subtle">{{ me().user.email }}</span>
        </span>
        <svg lucideEllipsis class="size-4 text-fg-subtle" aria-hidden="true"></svg>
      </button>
    }

    <ng-template #menu>
      <pf-menu class="w-[280px]">
        <pf-menu-label>Signed in as {{ me().user.full_name }}</pf-menu-label>
        <button pfMenuItem (triggered)="router.navigateByUrl('/profile')"><svg lucideUserRound></svg>My profile</button>
        <button pfMenuItem (triggered)="theme.toggle()">
          @if (theme.resolved() === 'dark') {
            <svg lucideSun></svg>
          } @else {
            <svg lucideMoon></svg>
          }
          {{ theme.resolved() === 'dark' ? 'Light theme' : 'Dark theme' }}
        </button>
        <pf-menu-separator />
        <button pfMenuItem danger (triggered)="signOut()"><svg lucideLogOut></svg>Sign out</button>
      </pf-menu>
    </ng-template>
  `,
})
export class AccountMenu {
  protected readonly auth = inject(AuthService);
  protected readonly router = inject(Router);
  protected readonly theme = inject(ThemeService);
  protected readonly alignEnd = MENU_ALIGN_END;
  protected readonly alignStart = MENU_ALIGN_START;

  /** signOut never rejects (it shows its own toast on failure), so nothing is left unhandled here. */
  protected signOut(): void {
    void this.auth.signOut();
  }

  readonly me = input.required<Me>();
  readonly compact = input(false, { transform: booleanAttribute });
}
