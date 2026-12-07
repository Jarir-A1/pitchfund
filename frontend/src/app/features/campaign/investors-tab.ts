import { ChangeDetectionStrategy, Component, computed, inject, input, model, output, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { injectMutation } from '@tanstack/angular-query';
import { LucideHandshake, LucidePlus } from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../core/api';
import type { components } from '../../core/api-types';
import { money } from '../../core/format';
import { injectInvestors, injectRefreshCampaign, type CampaignDetail, type InvestorRow } from '../../core/queries/campaign';
import { ToastService } from '../../core/toast';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardHeader } from '../../ui/card';
import { Meter, TABLE } from '../../ui/data';
import { ConfirmService, Dialog } from '../../ui/dialog';
import { EmptyState, Notice } from '../../ui/feedback';
import { Autofocus, Field, Input } from '../../ui/field';
import { PanelSkeleton, QueryError } from './common';
import { isEmail } from './email-chips';
import { InviteLinksDialog, type Invite } from './invite-links';
import { campaignHref, splitHref } from './paths';

type InviteBody = components['schemas']['InvestorInviteRequest'];
type InviteResult = components['schemas']['InvestorInviteResult'];
type InvestorType = InviteBody['investor_type'];

const TYPES: { value: InvestorType; label: string }[] = [
  { value: 'alumni', label: 'Alumni' },
  { value: 'industry', label: 'Industry partner' },
  { value: 'academic', label: 'Academic' },
  { value: 'other', label: 'Other' },
];

type InviteForm = { full_name: string; email: string; investor_type: InvestorType; organisation: string; balance: string };
const EMPTY_FORM: InviteForm = { full_name: '', email: '', investor_type: 'alumni', organisation: '', balance: '' };

@Component({
  selector: 'pf-invite-investor-dialog',
  imports: [Dialog, Button, Field, Input, Autofocus, Notice],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-dialog
      [(open)]="open"
      [dismissible]="!m.isPending()"
      title="Invite an investor"
      description="They get their own wallet and can back any team except by the rules you set."
      form
      (submitted)="submit()"
    >
      @let f = form();
      @let e = errors();
      <div class="space-y-4">
        <pf-field label="Full name" required [error]="e['full_name']" htmlFor="iv-name">
          <input pfInput id="iv-name" pfAutofocus [value]="f.full_name" (input)="set('full_name', $any($event.target).value)" [invalid]="!!e['full_name']" autocomplete="off" />
        </pf-field>
        <pf-field label="Email" required [error]="e['email']" htmlFor="iv-email">
          <input pfInput id="iv-email" type="email" [value]="f.email" (input)="set('email', $any($event.target).value)" [invalid]="!!e['email']" autocomplete="off" />
        </pf-field>
        <div class="grid gap-4 sm:grid-cols-2">
          <pf-field label="Type" htmlFor="iv-type" [error]="e['investor_type']">
            <select pfInput id="iv-type" (change)="set('investor_type', $any($event.target).value)">
              @for (t of types; track t.value) {
                <option [value]="t.value" [selected]="t.value === f.investor_type">{{ t.label }}</option>
              }
            </select>
          </pf-field>
          <pf-field label="Organisation" hint="Optional." htmlFor="iv-org" [error]="e['organisation']">
            <input pfInput id="iv-org" [value]="f.organisation" (input)="set('organisation', $any($event.target).value)" autocomplete="off" />
          </pf-field>
        </div>
        <pf-field label="Starting balance" [hint]="'Leave empty for the campaign default of ' + money(defaultBalance()) + '.'" [error]="e['balance']" htmlFor="iv-bal">
          <input
            pfInput
            id="iv-bal"
            inputmode="numeric"
            class="num max-w-[200px]"
            [value]="f.balance"
            (input)="onBalance($event)"
            [invalid]="!!e['balance']"
            [placeholder]="defaultBalance()"
          />
        </pf-field>
        @if (e['form']) {
          <pf-notice tone="danger">{{ e['form'] }}</pf-notice>
        }
      </div>
      <ng-container footer>
        <button pfButton type="button" variant="ghost" (click)="open.set(false)" [disabled]="m.isPending()">Cancel</button>
        <button pfButton type="submit" [loading]="m.isPending()">Send invitation</button>
      </ng-container>
    </pf-dialog>
  `,
})
export class InviteInvestorDialog {
  private readonly api = inject(Api);
  readonly campaignId = input.required<string>();
  readonly defaultBalance = input.required<number>();
  readonly open = model(false);
  readonly done = output<InviteResult>();
  protected readonly types = TYPES;
  protected readonly money = money;
  protected readonly form = signal<InviteForm>({ ...EMPTY_FORM });
  protected readonly errors = signal<Record<string, string>>({});

  protected readonly m = injectMutation(() => ({
    mutationFn: () => {
      const f = this.form();
      return this.api.post<InviteResult>(`/campaigns/${this.campaignId()}/investors`, {
        full_name: f.full_name.trim(),
        email: f.email.trim().toLowerCase(),
        investor_type: f.investor_type,
        organisation: f.organisation.trim() || null,
        opening_balance: f.balance ? Number(f.balance) : null,
      });
    },
    onSuccess: (r: InviteResult) => {
      this.form.set({ ...EMPTY_FORM });
      this.errors.set({});
      this.done.emit(r);
    },
    onError: (err: Error) => {
      if (err instanceof ApiError && err.field) this.errors.set({ [err.field === 'opening_balance' ? 'balance' : err.field]: err.message });
      else this.errors.set({ form: errorMessage(err) });
    },
  }));

  protected set<K extends keyof InviteForm>(k: K, v: InviteForm[K]): void {
    this.form.update((p) => ({ ...p, [k]: v }));
    this.errors.update((p) => ({ ...p, [k]: '', form: '' }));
  }

  protected onBalance(e: Event): void {
    const el = e.target as HTMLInputElement;
    const digits = el.value.replace(/\D/g, '');
    if (digits !== el.value) el.value = digits;
    this.set('balance', digits);
  }

  protected submit(): void {
    const f = this.form();
    const e: Record<string, string> = {};
    if (!f.full_name.trim()) e['full_name'] = "Enter the investor's name.";
    if (!isEmail(f.email.trim())) e['email'] = 'Enter a valid email address.';
    this.errors.set(e);
    if (Object.keys(e).length === 0) this.m.mutate();
  }
}

@Component({
  selector: 'pf-investors-tab',
  imports: [
    RouterLink,
    LucideHandshake,
    LucidePlus,
    Badge,
    Button,
    Card,
    CardHeader,
    Meter,
    ...TABLE,
    EmptyState,
    Notice,
    PanelSkeleton,
    QueryError,
    InviteInvestorDialog,
    InviteLinksDialog,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (q.isPending()) {
      <pf-panel-skeleton />
    } @else if (q.isError()) {
      <pf-query-error [error]="q.error()" (retry)="q.refetch()" />
    } @else if (q.data(); as d) {
      <div class="space-y-4">
        @if (!d.enabled) {
          <pf-notice tone="info" title="External investors are switched off">
            Turn them on in Settings, under Visibility and privacy, to invite alumni and industry guests.
            <a action pfButton size="sm" variant="secondary" [routerLink]="settingsLink().path" [queryParams]="settingsLink().query">Open settings</a>
          </pf-notice>
        }
        <pf-card>
          <pf-card-header
            title="Investors"
            [description]="'Each starts with ' + money(d.default_opening_balance) + ' unless you set another amount. A wallet is complete after backing ' + d.min_required + (d.min_required === 1 ? ' team.' : ' different teams.')"
          >
            <svg icon lucideHandshake class="size-4 text-fg-subtle" aria-hidden="true"></svg>
            <button actions pfButton size="sm" (click)="inviting.set(true)" [disabled]="!d.can_invite"><svg lucidePlus></svg>Invite investor</button>
          </pf-card-header>
          @if (d.investors.length === 0) {
            <pf-empty-state compact [icon]="handshakeIcon" title="No investors yet">
              Alumni and industry guests add outside perspective. Each one needs a wallet before they can back anyone.
              @if (d.can_invite) {
                <button action pfButton size="sm" (click)="inviting.set(true)"><svg lucidePlus></svg>Invite an investor</button>
              }
            </pf-empty-state>
          } @else {
            <div pfTableWrap>
              <table pfTable>
                <thead>
                  <tr>
                    <th pfTh>Investor</th>
                    <th pfTh>Type</th>
                    <th pfTh>Wallet</th>
                    <th pfTh numeric>Teams backed</th>
                    <th pfTh>Status</th>
                    <th pfTh><span class="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  @for (i of d.investors; track i.user_id) {
                    <tr pfTr [class.opacity-60]="i.revoked">
                      <td pfTd>
                        <div class="font-medium">{{ i.full_name }}</div>
                        <div class="text-[12.5px] text-fg-muted">{{ i.email }}</div>
                      </td>
                      <td pfTd>
                        <div class="capitalize">{{ i.investor_type ?? 'Other' }}</div>
                        @if (i.organisation) {
                          <div class="text-[12.5px] text-fg-muted">{{ i.organisation }}</div>
                        }
                      </td>
                      <td pfTd class="min-w-[200px]">
                        <pf-meter [value]="i.invested" [max]="i.opening_balance > 1 ? i.opening_balance : 1" tone="funding" size="sm" [label]="i.full_name + ' wallet used'" />
                        <div class="num mt-1 flex justify-between text-[12px] text-fg-muted">
                          <span>{{ money(i.invested) }} invested</span>
                          <span>{{ money(i.balance) }} left</span>
                        </div>
                      </td>
                      <td pfTd numeric>{{ i.distinct_teams }}</td>
                      <td pfTd>
                        <div class="flex flex-wrap gap-1">
                          @if (i.revoked) {
                            <pf-badge tone="danger">Removed</pf-badge>
                          } @else if (i.activated) {
                            <pf-badge tone="success">Active</pf-badge>
                          } @else {
                            <pf-badge tone="warning" title="They have not set a password yet.">Invited</pf-badge>
                          }
                          @if (!i.revoked) {
                            @if (i.complete) {
                              <pf-badge tone="funding">Complete</pf-badge>
                            } @else {
                              <pf-badge>Not complete</pf-badge>
                            }
                          }
                        </div>
                      </td>
                      <td pfTd class="text-right">
                        @if (!i.revoked && canRemove()) {
                          <button pfButton size="sm" variant="ghost" (click)="askRemove(i)" [disabled]="remove.isPending()">Remove</button>
                        }
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          }
        </pf-card>
        <pf-invite-investor-dialog [campaignId]="campaign().id" [defaultBalance]="d.default_opening_balance" [(open)]="inviting" (done)="onInvited($event)" />
      </div>
    }
    <pf-invite-links-dialog [invites]="links()" (closed)="links.set([])" title="Invitation created" />
  `,
})
export class InvestorsTab {
  private readonly api = inject(Api);
  private readonly toast = inject(ToastService);
  private readonly confirm = inject(ConfirmService);
  readonly campaign = input.required<CampaignDetail>();
  protected readonly money = money;
  protected readonly handshakeIcon = LucideHandshake;
  protected readonly q = injectInvestors(() => this.campaign().id);
  // Investors feed the readiness checks, so refresh the whole campaign, not only this list.
  protected readonly refresh = injectRefreshCampaign(() => this.campaign().id);
  protected readonly inviting = signal(false);
  protected readonly links = signal<Invite[]>([]);
  // Undo re-invites the investor, which the backend only allows while inviting is allowed.
  protected readonly canUndo = computed(() => this.q.data()?.can_invite ?? false);
  // The backend refuses removal once the campaign is archived.
  protected readonly canRemove = computed(() => this.campaign().status !== 'archived');
  protected readonly settingsLink = computed(() => splitHref(campaignHref(this.campaign().id, 'settings')));

  protected readonly reinstate = injectMutation(() => ({
    mutationFn: (body: InviteBody) => this.api.post<InviteResult>(`/campaigns/${this.campaign().id}/investors`, body),
    onSuccess: async () => {
      await this.refresh();
      this.toast.success('Investor restored.');
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected readonly remove = injectMutation(() => ({
    mutationFn: ({ inv }: { inv: InvestorRow; undo: boolean }) => this.api.delete<InvestorRow>(`/campaigns/${this.campaign().id}/investors/${inv.user_id}`),
    onSuccess: async (_r: InvestorRow, { inv, undo }: { inv: InvestorRow; undo: boolean }) => {
      await this.refresh();
      this.toast.message(`${inv.full_name} removed.`, {
        description: 'Their investments stay in place.',
        duration: 9000,
        action: undo
          ? {
              label: 'Undo',
              onClick: () =>
                this.reinstate.mutate({
                  full_name: inv.full_name,
                  email: inv.email,
                  investor_type: (inv.investor_type as InvestorType) ?? 'other',
                  organisation: inv.organisation,
                  opening_balance: inv.opening_balance,
                }),
            }
          : undefined,
      });
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));

  protected onInvited(r: InviteResult): void {
    this.inviting.set(false);
    void this.refresh();
    this.toast.success(r.reinstated ? `${r.investor.full_name} is back on the campaign.` : `${r.investor.full_name} invited.`);
    if (r.invite.needs_activation) this.links.set([r.invite]);
  }

  protected async askRemove(inv: InvestorRow): Promise<void> {
    const undo = this.canUndo();
    const { confirmed } = await this.confirm.ask({
      title: `Remove ${inv.full_name}?`,
      message: `They can no longer sign in to this campaign or invest. The ${money(inv.invested)} they already invested stays with the teams. ${
        undo ? 'You can undo this straight afterwards.' : 'This cannot be undone at this stage.'
      }`,
      confirmLabel: 'Remove investor',
      tone: 'danger',
    });
    // Remember what the dialog promised, so the toast offers Undo only when it said so.
    if (confirmed) this.remove.mutate({ inv, undo });
  }
}
