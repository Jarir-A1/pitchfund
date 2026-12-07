import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink, RouterOutlet } from '@angular/router';
import { QueryClient, injectMutation, injectQuery } from '@tanstack/angular-query';
import { LucideShieldCheck } from '@lucide/angular';
import { Api, ApiError, errorMessage } from '../../core/api';
import { AuthService, homeFor } from '../../core/auth';
import { injectCampaignEvents } from '../../core/events';
import { campaignKeys, type CampaignDetail } from '../../core/queries/campaign';
import { injectNotice, type NoticeOut } from '../../core/queries/participant';
import { ToastService } from '../../core/toast';
import { Button } from '../../ui/button';
import { Dialog } from '../../ui/dialog';
import { Notice, Skeleton } from '../../ui/feedback';

/** The data notice every participant reads before using a campaign (FR33). Closed only by acknowledging. */
@Component({
  selector: 'pf-data-notice-gate',
  imports: [Dialog, Button, Notice, Skeleton, LucideShieldCheck],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- The server says there is nothing to acknowledge (already done, or not allowed now): do not lock the viewer out. -->
    @if (!(notice.data() && notice.data()!.can_acknowledge === false)) {
      <pf-dialog
        [open]="true"
        [closable]="false"
        title="How your data is used"
        [description]="notice.data() ? notice.data()!.campaign_title + ', run by ' + notice.data()!.lecturer_name : 'Please read this before you continue.'"
        size="md"
      >
        @if (notice.isLoading()) {
          <div class="space-y-2">
            <pf-skeleton class="h-4 w-full" />
            <pf-skeleton class="h-4 w-5/6" />
            <pf-skeleton class="h-4 w-2/3" />
          </div>
        }
        @if (notice.isError()) {
          <pf-notice tone="danger" title="We could not load the notice">{{ errorMessage(notice.error()) }}</pf-notice>
        }
        @if (notice.data(); as n) {
          <div class="space-y-3 text-[13.5px] leading-relaxed">
            <p class="whitespace-pre-wrap text-fg">{{ n.text }}</p>
            <p class="text-fg-muted">
              Your data is kept for <span class="num font-medium text-fg">{{ n.retention_days }}</span> days after the campaign ends. You must acknowledge
              this notice to use PitchFund.
            </p>
          </div>
        }
        <!-- The toast sits outside the dialog, so a failed save is also written here. -->
        @if (ack.isError()) {
          <pf-notice tone="danger" title="Your acknowledgement was not saved" class="mt-3">{{ errorMessage(ack.error()) }}</pf-notice>
        }
        <ng-container footer>
          <button pfButton [loading]="ack.isPending()" [disabled]="!notice.data()" (click)="ack.mutate()"><svg lucideShieldCheck></svg>I have read this</button>
        </ng-container>
      </pf-dialog>
    }
  `,
})
export class DataNoticeGate {
  private readonly api = inject(Api);
  private readonly qc = inject(QueryClient);
  private readonly toast = inject(ToastService);
  readonly cid = input.required<string>();
  protected readonly errorMessage = errorMessage;
  protected readonly notice = injectNotice(this.cid);
  protected readonly ack = injectMutation(() => ({
    mutationFn: () => this.api.post<NoticeOut>(`/me/notices/${this.cid()}/ack`),
    onSuccess: () => {
      this.toast.success('Thank you. Your acknowledgement is recorded.');
      void this.qc.invalidateQueries({ queryKey: ['campaign', this.cid()] });
      void this.qc.invalidateQueries({ queryKey: ['notice', this.cid()] });
    },
    onError: (e: Error) => this.toast.error(errorMessage(e)),
  }));
}

/**
 * Layout for /student/c/:cid and /investor/c/:cid: loads the campaign, starts the live
 * stream and gates on the data notice (FR33).
 */
@Component({
  selector: 'pf-campaign-layout',
  imports: [RouterOutlet, RouterLink, Button, Notice, Skeleton, DataNoticeGate],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (campaign.isLoading()) {
      <div class="space-y-4" aria-busy="true">
        <pf-skeleton class="h-7 w-64" />
        <pf-skeleton class="h-4 w-96 max-w-full" />
        <div class="grid gap-4 sm:grid-cols-3">
          <pf-skeleton class="h-28" />
          <pf-skeleton class="h-28" />
          <pf-skeleton class="h-28" />
        </div>
      </div>
    } @else if (campaign.data(); as c) {
      <router-outlet />
      @if (needsNotice()) {
        <pf-data-notice-gate [cid]="cid()" />
      }
    } @else if (gone()) {
      <pf-notice tone="neutral" title="This campaign is no longer available">
        Your lecturer may have deleted it, or you no longer take part in it.
        <a action pfButton size="sm" variant="secondary" [routerLink]="home()">Go to my campaigns</a>
      </pf-notice>
    } @else {
      <pf-notice tone="danger" title="We could not open this campaign">
        {{ errorMessage(campaign.error()) }}
        <button action pfButton size="sm" variant="secondary" (click)="campaign.refetch()">Try again</button>
      </pf-notice>
    }
  `,
})
export class CampaignLayout {
  private readonly api = inject(Api);
  private readonly auth = inject(AuthService);
  readonly cid = input.required<string>();
  protected readonly errorMessage = errorMessage;
  protected readonly events = injectCampaignEvents(this.cid);
  protected readonly campaign = injectQuery(() => ({
    queryKey: campaignKeys.detail(this.cid()),
    queryFn: () => this.api.get<CampaignDetail>(`/campaigns/${this.cid()}`),
    enabled: !!this.cid(),
  }));
  /** The campaign was deleted, or this user no longer takes part in it. */
  protected readonly gone = computed(() => {
    const err = this.campaign.error();
    return err instanceof ApiError && (err.status === 404 || err.status === 403);
  });
  protected readonly home = computed(() => homeFor(this.auth.me.data()));
  /** An archived campaign is a read-only record and its notice cannot be acknowledged, so it never blocks. */
  protected readonly needsNotice = computed(() => {
    const c = this.campaign.data();
    return !!c && c.viewer.notice_acknowledged === false && c.status !== 'archived';
  });
}

/** The campaign the participant pages are in (also loaded by the layout, so it is usually cached). */
export function injectParticipantCampaign(cid: () => string) {
  const api = inject(Api);
  return injectQuery(() => ({
    queryKey: campaignKeys.detail(cid()),
    queryFn: () => api.get<CampaignDetail>(`/campaigns/${cid()}`),
    enabled: !!cid(),
  }));
}
