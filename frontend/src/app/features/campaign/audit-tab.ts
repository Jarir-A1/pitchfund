import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { injectMutation } from '@tanstack/angular-query';
import { LucideDownload, LucideHistory, LucideShieldCheck, LucideTriangleAlert } from '@lucide/angular';
import { Api, errorMessage } from '../../core/api';
import type { components } from '../../core/api-types';
import { dateTime, relative } from '../../core/format';
import { pluralize } from '../../core/utils';
import { injectAuditLog, type CampaignDetail } from '../../core/queries/campaign';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardHeader } from '../../ui/card';
import { TABLE } from '../../ui/data';
import { EmptyState, Notice } from '../../ui/feedback';
import { Input } from '../../ui/field';
import { PanelSkeleton, QueryError } from './common';

type Verify = components['schemas']['AuditVerifyOut'];

const FILTERS: { value: string; label: string }[] = [
  { value: '', label: 'All actions' },
  { value: 'campaign.', label: 'Campaign and settings' },
  { value: 'team.', label: 'Teams' },
  { value: 'investor.', label: 'Investors' },
  { value: 'ledger.', label: 'Investments' },
  { value: 'rubric.', label: 'Rubric' },
  { value: 'brief.', label: 'Brief' },
  { value: 'submission.', label: 'Submissions' },
  { value: 'judge.', label: 'AI Judge runs' },
  { value: 'score.', label: 'Score overrides' },
  { value: 'award.', label: 'Awards' },
  { value: 'notice.', label: 'Data notice' },
];

@Component({
  selector: 'pf-audit-tab',
  imports: [Badge, Button, Card, CardHeader, ...TABLE, EmptyState, Notice, Input, PanelSkeleton, QueryError, LucideDownload, LucideHistory, LucideShieldCheck],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block space-y-4' },
  template: `
    @if (verify.data(); as v) {
      <pf-notice [tone]="v.intact ? 'success' : 'danger'" [icon]="v.intact ? shieldIcon : alertIcon" [title]="v.intact ? 'The audit chain is intact' : 'The audit chain is broken'">
        {{ v.message }} Checked {{ pluralize(v.checked, 'entry', 'entries') }}, {{ v.campaign_entries }} of them in this campaign, {{ relative(v.checked_at) }}.
      </pf-notice>
    }
    @if (verify.isError()) {
      <pf-notice tone="danger" title="We could not check the chain">{{ errorMessage(verify.error()) }}</pf-notice>
    }

    <pf-card>
      <pf-card-header
        title="Audit trail"
        description="Every change to this campaign, newest first. Each entry is linked to the one before it, so edits made outside PitchFund show up."
      >
        <svg icon lucideHistory class="size-4 text-fg-subtle" aria-hidden="true"></svg>
        <ng-container actions>
          <button pfButton size="sm" variant="secondary" (click)="verify.mutate()" [loading]="verify.isPending()"><svg lucideShieldCheck></svg>Verify chain</button>
          <a pfButton size="sm" variant="secondary" [href]="csv()" download><svg lucideDownload></svg>Export CSV</a>
        </ng-container>
      </pf-card-header>
      <div class="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3 sm:px-5">
        <label for="audit-filter" class="text-[13px] font-medium">Show</label>
        <select pfInput id="audit-filter" class="max-w-[260px]" (change)="action.set($any($event.target).value)">
          @for (f of filters; track f.value) {
            <option [value]="f.value" [selected]="f.value === action()">{{ f.label }}</option>
          }
        </select>
        <span class="num text-[12.5px] text-fg-subtle">{{ entries().length }} shown</span>
      </div>

      @if (q.isPending()) {
        <div class="p-4"><pf-panel-skeleton [rows]="5" /></div>
      } @else if (q.isError()) {
        <div class="p-4"><pf-query-error [error]="q.error()" (retry)="q.refetch()" /></div>
      } @else if (entries().length === 0) {
        <pf-empty-state compact [icon]="historyIcon" title="Nothing recorded for this filter">Choose All actions to see everything.</pf-empty-state>
      } @else {
        <div pfTableWrap>
          <table pfTable>
            <thead>
              <tr>
                <th pfTh>When</th>
                <th pfTh>Who</th>
                <th pfTh>What happened</th>
                <th pfTh>Entry</th>
              </tr>
            </thead>
            <tbody>
              @for (e of entries(); track e.id) {
                @let reason = reasonOf(e.payload);
                <tr pfTr>
                  <td pfTd class="whitespace-nowrap align-top text-fg-muted">{{ dateTime(e.created_at) }}</td>
                  <td pfTd class="whitespace-nowrap align-top">
                    <div>{{ e.actor_name ?? 'System' }}</div>
                    @if (e.actor_name && e.actor_role) {
                      <div class="text-[12px] capitalize text-fg-subtle">{{ e.actor_role }}</div>
                    }
                  </td>
                  <td pfTd class="min-w-[260px] align-top">
                    <div>{{ e.summary }}</div>
                    @if (reason) {
                      <div class="mt-1 text-[12.5px] text-fg-muted">Reason: <span class="quote">{{ reason }}</span></div>
                    }
                  </td>
                  <td pfTd class="whitespace-nowrap align-top">
                    <pf-badge tone="outline" [attr.title]="'Hash ' + e.hash">#{{ e.id }}</pf-badge>
                    <div class="mt-1 font-mono text-[11px] text-fg-subtle" [title]="e.hash">{{ e.hash.slice(0, 10) }}</div>
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        @if (q.hasNextPage()) {
          <div class="flex justify-center border-t border-line p-3">
            <button pfButton variant="secondary" size="sm" (click)="q.fetchNextPage()" [loading]="q.isFetchingNextPage()">Load more</button>
          </div>
        }
      }
    </pf-card>
  `,
})
export class AuditTab {
  private readonly api = inject(Api);
  readonly campaign = input.required<CampaignDetail>();
  protected readonly filters = FILTERS;
  protected readonly dateTime = dateTime;
  protected readonly relative = relative;
  protected readonly pluralize = pluralize;
  protected readonly errorMessage = errorMessage;
  protected readonly shieldIcon = LucideShieldCheck;
  protected readonly alertIcon = LucideTriangleAlert;
  protected readonly historyIcon = LucideHistory;
  protected readonly action = signal('');
  protected readonly q = injectAuditLog(() => this.campaign().id, this.action);
  protected readonly verify = injectMutation(() => ({
    mutationFn: () => this.api.get<Verify>(`/campaigns/${this.campaign().id}/audit/verify`),
  }));
  protected readonly entries = computed(() => this.q.data()?.pages.flatMap((p) => p.entries) ?? []);
  protected readonly csv = computed(
    () => `/api/campaigns/${this.campaign().id}/audit/export.csv${this.action() ? `?action=${encodeURIComponent(this.action())}` : ''}`,
  );

  protected reasonOf(payload: unknown): string | null {
    // Most actions store `reason`; score overrides store `reason_text`.
    const p = payload as Record<string, unknown> | null | undefined;
    const reason = p?.['reason'] ?? p?.['reason_text'];
    return typeof reason === 'string' && reason.trim() ? reason : null;
  }
}
