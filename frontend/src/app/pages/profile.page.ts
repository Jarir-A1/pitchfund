import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { injectQuery } from '@tanstack/angular-query';
import { LucideBadgeCheck, LucidePencil } from '@lucide/angular';
import { Api, errorMessage } from '../core/api';
import { AuthService, ROLE_LABEL } from '../core/auth';
import { date, relative } from '../core/format';
import { accountKeys, type Profile } from '../core/queries/account';
import {
  ChangePasswordDialog,
  EditNameDialog,
  FairnessCard,
  NoticesCard,
  SessionCard,
  WalletsCard,
} from '../features/account/profile-cards';
import { injectCrumbs } from '../shell/shell-state';
import { Badge } from '../ui/badge';
import { Button } from '../ui/button';
import { Card, CardBody, CardHeader } from '../ui/card';
import { Notice, Skeleton } from '../ui/feedback';
import { Avatar } from '../ui/identity';
import { PageHeader, Split } from '../ui/page';

const INVESTOR_TYPE: Record<string, string> = {
  alumni: 'Alumni',
  industry: 'Industry professional',
  academic: 'Academic',
  other: 'Other',
};

@Component({
  selector: 'pf-profile-page',
  imports: [
    LucideBadgeCheck,
    LucidePencil,
    ChangePasswordDialog,
    EditNameDialog,
    FairnessCard,
    NoticesCard,
    SessionCard,
    WalletsCard,
    Badge,
    Button,
    Card,
    CardBody,
    CardHeader,
    Notice,
    Skeleton,
    Avatar,
    PageHeader,
    Split,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (me(); as me) {
      <pf-page-header title="Profile" description="Your account, your wallets and your privacy choices." />
      <pf-split>
        <ng-container main>
          <pf-card>
            <pf-card-body class="flex flex-wrap items-center gap-4">
              <pf-avatar [name]="me.user.full_name" size="lg" />
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-2">
                  <h2 class="text-[18px] font-semibold">{{ me.user.full_name }}</h2>
                  <pf-badge tone="primary">{{ roleLabel[me.user.role] }}</pf-badge>
                  @if (me.user.email_verified) {
                    <pf-badge tone="success"><svg lucideBadgeCheck></svg>Email confirmed</pf-badge>
                  } @else {
                    <pf-badge tone="warning" dot>Email not confirmed</pf-badge>
                  }
                </div>
                <p class="mt-0.5 break-all text-[13.5px] text-fg-muted">{{ me.user.email }}</p>
              </div>
              <button pfButton variant="secondary" size="sm" (click)="nameOpen.set(true)"><svg lucidePencil></svg>Edit name</button>
            </pf-card-body>
          </pf-card>

          <pf-card>
            <pf-card-header title="Account details" />
            <pf-card-body>
              @if (profile.isError()) {
                <pf-notice tone="warning">{{ profileError() }}</pf-notice>
              } @else {
                <dl class="grid grid-cols-[minmax(120px,40%)_1fr] gap-y-3 text-[13.5px]">
                  @for (item of details(); track item.label) {
                    <dt class="pr-4 text-fg-muted">{{ item.label }}</dt>
                    <dd [class]="item.numeric ? 'num min-w-0 text-fg' : 'min-w-0 text-fg'">{{ item.value }}</dd>
                  }
                </dl>
              }
            </pf-card-body>
          </pf-card>

          @if (participant() && participantMemberships().length > 0) {
            <pf-wallets-card [memberships]="participantMemberships()" />
          }
          @if (me.user.role === 'student') {
            <pf-fairness-card />
          }
          @if (participant() && participantMemberships().length > 0) {
            <pf-notices-card [memberships]="participantMemberships()" />
          }
        </ng-container>
        <ng-container aside>
          <pf-session-card [me]="me" [profile]="profile.data()" (changePassword)="pwOpen.set(true)" />
        </ng-container>
      </pf-split>
      @if (pwOpen()) {
        <pf-change-password-dialog (closed)="pwOpen.set(false)" />
      }
      @if (nameOpen()) {
        <pf-edit-name-dialog [current]="me.user.full_name" (closed)="nameOpen.set(false)" />
      }
    } @else {
      <pf-skeleton class="h-64" />
    }
  `,
})
export class ProfilePage {
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  protected readonly roleLabel = ROLE_LABEL;
  protected readonly me = this.auth.me.data;
  protected readonly pwOpen = signal(false);
  protected readonly nameOpen = signal(false);

  protected readonly profile = injectQuery(() => ({
    queryKey: accountKeys.profile,
    queryFn: () => this.api.get<Profile>('/me/profile'),
  }));
  protected readonly profileError = computed(() => errorMessage(this.profile.error()));

  protected readonly participant = computed(() => {
    const role = this.me()?.user.role;
    return role === 'student' || role === 'investor';
  });
  protected readonly participantMemberships = computed(() =>
    (this.me()?.memberships ?? []).filter((m) => m.role === 'student' || m.role === 'investor'),
  );

  protected readonly details = computed(() => {
    const me = this.me();
    if (!me) return [];
    const role = me.user.role;
    const p = this.profile.data();
    const rows: { label: string; value: string | number; numeric?: boolean }[] = [{ label: 'Role', value: ROLE_LABEL[role] }];
    if (role === 'student') rows.push({ label: 'Campaigns joined', value: this.participantMemberships().length, numeric: true });
    if (role === 'investor') {
      rows.push({
        label: 'Investor type',
        value: me.user.investor_type ? (INVESTOR_TYPE[me.user.investor_type] ?? me.user.investor_type) : 'Not set',
      });
      if (p?.organisation) rows.push({ label: 'Organisation', value: p.organisation });
    }
    if (role === 'lecturer' || role === 'admin') rows.push({ label: 'Department', value: p?.department ?? 'Not set' });
    if (role === 'lecturer') rows.push({ label: 'Campaigns', value: me.memberships.length, numeric: true });
    rows.push({ label: 'Member since', value: date(me.user.created_at) });
    if (p?.last_login_at) rows.push({ label: 'Last sign-in', value: relative(p.last_login_at) });
    return rows;
  });

  constructor() {
    injectCrumbs(() => [{ label: 'Profile' }]);
  }
}
