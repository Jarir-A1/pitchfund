import { CdkMenuTrigger } from '@angular/cdk/menu';
import { ChangeDetectionStrategy, Component, booleanAttribute, inject, input } from '@angular/core';
import { Router } from '@angular/router';
import { injectMutation, injectQuery } from '@tanstack/angular-query';
import { LucideEllipsis, LucideLogOut, LucideMoon, LucideRefreshCw, LucideSun, LucideUserRound, LucideUsers } from '@lucide/angular';
import { Api, errorMessage } from '../core/api';
import { AuthService, ROLE_LABEL, homeFor, type Me } from '../core/auth';
import { ThemeService } from '../core/theme';
import { ToastService } from '../core/toast';
import { Badge } from '../ui/badge';
import { ConfirmService } from '../ui/dialog';
import { Avatar } from '../ui/identity';
import { MENU, MENU_ALIGN_END, MENU_ALIGN_START } from '../ui/menu';

type DemoAccount = { demo_key: string; full_name: string; role: string; role_label: string; email: string; blurb: string };
type DemoAccounts = { accounts: DemoAccount[]; demo_password: string };

@Component({
  selector: 'pf-account-menu',
  imports: [
    CdkMenuTrigger,
    ...MENU,
    Avatar,
    Badge,
    LucideEllipsis,
    LucideLogOut,
    LucideMoon,
    LucideSun,
    LucideRefreshCw,
    LucideUserRound,
    LucideUsers,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @if (compact()) {
      <button
        type="button"
        aria-label="Account menu"
        class="ml-1 rounded-full ring-offset-2 focus-visible:ring-2 focus-visible:ring-focus"
        [cdkMenuTriggerFor]="menu"
        [cdkMenuPosition]="alignEnd"
      >
        <pf-avatar [name]="me().user.full_name" size="sm" />
      </button>
    } @else {
      <button
        type="button"
        class="flex w-full items-center gap-2.5 rounded-[var(--r)] p-1.5 text-left hover:bg-surface-3"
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
        <pf-menu-label>
          Signed in as {{ me().user.full_name }}
          @if (me().impersonating) {
            <pf-badge tone="warning" class="ml-1.5">demo switch</pf-badge>
          }
        </pf-menu-label>
        <button pfMenuItem (triggered)="router.navigateByUrl('/profile')"><svg lucideUserRound></svg>My profile</button>
        <button pfMenuItem (triggered)="theme.toggle()">
          @if (theme.resolved() === 'dark') {
            <svg lucideSun></svg>
          } @else {
            <svg lucideMoon></svg>
          }
          {{ theme.resolved() === 'dark' ? 'Light theme' : 'Dark theme' }}
        </button>
        @if (me().demo_mode && (demoAccounts.data()?.accounts?.length ?? 0) > 0) {
          <pf-menu-separator />
          <pf-menu-label>Switch demo account</pf-menu-label>
          @for (a of demoAccounts.data()!.accounts; track a.demo_key) {
            <button pfMenuItem [checked]="a.email.toLowerCase() === me().user.email.toLowerCase()" (triggered)="switchAccount.mutate(a.demo_key)">
              <svg lucideUsers></svg>{{ a.full_name }} · {{ a.role_label }}
            </button>
          }
          <button pfMenuItem (triggered)="askReset()"><svg lucideRefreshCw></svg>Reset demo data</button>
        }
        <pf-menu-separator />
        <button pfMenuItem danger (triggered)="auth.signOut()"><svg lucideLogOut></svg>Sign out</button>
      </pf-menu>
    </ng-template>
  `,
})
export class AccountMenu {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  protected readonly auth = inject(AuthService);
  protected readonly router = inject(Router);
  protected readonly theme = inject(ThemeService);
  protected readonly alignEnd = MENU_ALIGN_END;
  protected readonly alignStart = MENU_ALIGN_START;

  readonly me = input.required<Me>();
  readonly compact = input(false, { transform: booleanAttribute });

  protected readonly demoAccounts = injectQuery(() => ({
    queryKey: ['demo-accounts'],
    queryFn: () => this.api.get<DemoAccounts>('/demo/accounts'),
    enabled: this.me().demo_mode,
    staleTime: 300_000,
  }));

  protected readonly switchAccount = injectMutation(() => ({
    mutationFn: (demo_key: string) => this.api.post<Me>('/demo/switch', { demo_key }),
    onSuccess: async () => {
      const fresh = await this.auth.loadSignedInUser();
      this.toast.success(`Signed in as ${fresh?.user.full_name}`, { description: fresh ? ROLE_LABEL[fresh.user.role] : undefined });
      await this.router.navigateByUrl(homeFor(fresh), { replaceUrl: true });
    },
    onError: (err: Error) => this.toast.error(errorMessage(err)),
  }));

  protected readonly resetDemo = injectMutation(() => ({
    mutationFn: () => this.api.post('/demo/reset'),
    onSuccess: async () => {
      this.toast.success('Demo data reset', { description: 'Everything is back to the starting point.' });
      const fresh = await this.auth.loadSignedInUser();
      await this.router.navigateByUrl(homeFor(fresh), { replaceUrl: true });
    },
    onError: (err: Error) => this.toast.error(errorMessage(err)),
  }));

  protected async askReset(): Promise<void> {
    const { confirmed } = await this.confirm.ask({
      title: 'Reset the demo?',
      message:
        'All demo data goes back to the starting point: new campaigns, teams, investments, uploads and judging results are removed. You stay signed in.',
      confirmLabel: 'Reset everything',
      tone: 'danger',
    });
    if (confirmed) this.resetDemo.mutate();
  }
}
