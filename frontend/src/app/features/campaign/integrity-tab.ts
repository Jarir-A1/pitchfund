import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { LucideEyeOff, LucideRefreshCw, LucideRepeat2, LucideShieldCheck, LucideTextCursorInput, LucideWallet } from '@lucide/angular';
import { money, num, relative } from '../../core/format';
import { injectIntegrity, type CampaignDetail } from '../../core/queries/campaign';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { Meter, TABLE } from '../../ui/data';
import { EmptyState, Notice } from '../../ui/feedback';
import { PanelSkeleton, QueryError } from './common';
import { FlowGraph } from './flow-graph';

@Component({
  selector: 'pf-integrity-tab',
  imports: [
    Badge,
    Button,
    Card,
    CardBody,
    CardHeader,
    Meter,
    ...TABLE,
    EmptyState,
    Notice,
    PanelSkeleton,
    QueryError,
    FlowGraph,
    LucideEyeOff,
    LucideRefreshCw,
    LucideRepeat2,
    LucideTextCursorInput,
    LucideWallet,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (q.isPending()) {
      <pf-panel-skeleton [rows]="5" />
    } @else if (q.isError()) {
      <pf-query-error [error]="q.error()" (retry)="q.refetch()" />
    } @else if (q.data(); as r) {
      <div class="space-y-5">
        <pf-notice
          [tone]="r.items_to_review > 0 ? 'warning' : 'success'"
          [icon]="r.items_to_review > 0 ? null : shieldIcon"
          [title]="r.items_to_review > 0 ? r.items_to_review + ' ' + (r.items_to_review === 1 ? 'thing' : 'things') + ' to review before you publish' : 'Nothing to review right now'"
        >
          <ul class="list-disc space-y-0.5 pl-5">
            @for (s of r.summary; track s) {
              <li>{{ s }}</li>
            }
          </ul>
          <p class="mt-2 text-[12px] opacity-80">Checked {{ relative(r.generated_at) }}. You acknowledge this report when you confirm awards.</p>
          <button action pfButton size="sm" variant="secondary" (click)="q.refetch()" [loading]="q.isFetching()"><svg lucideRefreshCw></svg>Refresh</button>
        </pf-notice>

        <!-- Reciprocity -->
        <pf-card>
          <pf-card-header title="Reciprocal funding" [description]="r.reciprocity.explanation">
            <svg icon lucideRepeat2 class="size-4 text-fg-subtle" aria-hidden="true"></svg>
            <pf-badge actions [tone]="r.reciprocity.flagged_count ? 'danger' : 'success'">{{ r.reciprocity.flagged_count }} flagged</pf-badge>
          </pf-card-header>
          <div class="grid gap-0 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
            <pf-card-body class="border-b border-line lg:border-b-0 lg:border-r">
              @if (r.graph.nodes.length < 2) {
                <pf-empty-state compact title="Not enough teams to draw a graph">Form at least two teams.</pf-empty-state>
              } @else {
                <pf-flow-graph [graph]="r.graph" />
              }
            </pf-card-body>
            <div class="min-w-0">
              @if (r.reciprocity.pairs.length === 0) {
                <pf-empty-state compact title="No pairs to compare">Pairs appear once teams have invested in each other.</pf-empty-state>
              } @else {
                <div pfTableWrap>
                  <table pfTable>
                    <thead>
                      <tr>
                        <th pfTh>Pair</th>
                        <th pfTh numeric>A to B</th>
                        <th pfTh numeric>B to A</th>
                        <th pfTh numeric>Symmetry</th>
                        <th pfTh>Result</th>
                      </tr>
                    </thead>
                    <tbody>
                      @for (p of r.reciprocity.pairs; track p.team_a.team_id + '-' + p.team_b.team_id) {
                        <tr pfTr [class.bg-danger-soft]="p.flagged">
                          <td pfTd>
                            <div class="font-medium">{{ p.team_a.name }}</div>
                            <div class="text-fg-muted">{{ p.team_b.name }}</div>
                          </td>
                          <td pfTd numeric>{{ money(p.a_to_b) }}</td>
                          <td pfTd numeric>{{ money(p.b_to_a) }}</td>
                          <td pfTd numeric>{{ round(p.symmetry * 100) }}%</td>
                          <td pfTd>
                            @if (p.flagged) {
                              <pf-badge tone="danger">Review</pf-badge>
                            } @else {
                              <pf-badge tone="neutral">Normal</pf-badge>
                            }
                          </td>
                        </tr>
                      }
                    </tbody>
                  </table>
                  <ul class="space-y-2 border-t border-line px-4 py-3 text-[12.5px] text-fg-muted sm:px-5">
                    @for (p of flaggedPairs(); track p.team_a.team_id + '-' + p.team_b.team_id) {
                      <li>{{ p.explanation }}</li>
                    }
                    <li class="text-fg-subtle">
                      A pair is flagged when the flows are at least {{ round(r.reciprocity.thresholds.min_symmetry * 100) }}% symmetric and the smaller flow is at least
                      {{ round(r.reciprocity.thresholds.min_share * 100) }}% of what the smaller team invested.
                    </li>
                  </ul>
                </div>
              }
            </div>
          </div>
        </pf-card>

        <!-- Sanitisation -->
        <pf-card>
          <pf-card-header title="Text removed before the AI read it" description="Hidden text and instruction-like text in a proposal is removed first. It can never count as evidence.">
            <svg icon lucideEyeOff class="size-4 text-fg-subtle" aria-hidden="true"></svg>
            <pf-badge actions [tone]="r.sanitisation.length ? 'warning' : 'success'">{{ r.sanitisation.length }} {{ r.sanitisation.length === 1 ? 'submission' : 'submissions' }}</pf-badge>
          </pf-card-header>
          @if (r.sanitisation.length === 0) {
            <pf-empty-state compact [icon]="shieldIcon" title="Nothing was removed">Every current submission was clean.</pf-empty-state>
          } @else {
            <ul class="divide-y divide-line">
              @for (s of r.sanitisation; track s.submission_id) {
                <li class="space-y-3 px-4 py-4 sm:px-5">
                  <div class="flex flex-wrap items-center gap-2">
                    <span class="font-medium">{{ s.team.name }}</span>
                    <span class="text-[12.5px] text-fg-subtle">{{ s.team.code }}, version {{ s.version_no }}</span>
                    @if (s.hidden_text_removed > 0) {
                      <pf-badge tone="warning">{{ num(s.hidden_text_removed) }} characters of hidden text removed</pf-badge>
                    }
                    @if (s.injection_spans > 0) {
                      <pf-badge tone="danger">{{ s.injection_spans }} instruction-like {{ s.injection_spans === 1 ? 'passage' : 'passages' }} removed</pf-badge>
                    }
                    @for (reason of s.hidden_reasons; track reason) {
                      <pf-badge tone="outline">{{ spaced(reason) }}</pf-badge>
                    }
                  </div>
                  <p class="text-[13px] text-fg-muted">{{ s.explanation }}</p>
                  @if (s.samples.length > 0) {
                    <div class="space-y-2">
                      <div class="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">What was removed</div>
                      @for (t of s.samples; track $index) {
                        <blockquote class="quote rounded-r-[var(--r)] border-l-[3px] border-l-danger bg-surface-2 py-2 pl-3 pr-3 text-[13.5px]">{{ t }}</blockquote>
                      }
                    </div>
                  }
                </li>
              }
            </ul>
          }
        </pf-card>

        <!-- Stuffing -->
        <pf-card>
          <pf-card-header title="Keyword stuffing" [description]="r.stuffing.explanation">
            <svg icon lucideTextCursorInput class="size-4 text-fg-subtle" aria-hidden="true"></svg>
            @if (r.stuffing.run_id) {
              <pf-badge actions [tone]="r.stuffing.flags.length ? 'warning' : 'success'">{{ r.stuffing.flags.length }} flagged</pf-badge>
            } @else {
              <pf-badge actions>No judging run yet</pf-badge>
            }
          </pf-card-header>
          @if (!r.stuffing.run_id) {
            <pf-empty-state compact title="Checked after the AI Judge runs">Evidence is checked for repeated rubric words once there is an official judging run.</pf-empty-state>
          } @else if (r.stuffing.flags.length === 0) {
            <pf-empty-state compact [icon]="shieldIcon" title="No stuffing found">
              {{ r.stuffing.run_is_stale ? 'This is from an out-of-date run. Run the AI Judge again for a fresh check.' : 'The cited evidence reads naturally.' }}
            </pf-empty-state>
          } @else {
            <div pfTableWrap>
              <table pfTable>
                <thead>
                  <tr>
                    <th pfTh>Team</th>
                    <th pfTh>Criterion</th>
                    <th pfTh numeric>Score</th>
                    <th pfTh>Why it was flagged</th>
                  </tr>
                </thead>
                <tbody>
                  @for (f of r.stuffing.flags; track f.score_id) {
                    <tr pfTr>
                      <td pfTd class="align-top font-medium">{{ f.team.name }}</td>
                      <td pfTd class="align-top">{{ f.criterion_code }} {{ f.criterion_title }}</td>
                      <td pfTd numeric class="align-top">{{ f.score ?? '—' }}/{{ f.max_score }}</td>
                      <td pfTd class="max-w-[420px] align-top">
                        <div class="flex flex-wrap gap-1">
                          @for (x of f.flags; track x) {
                            <pf-badge tone="warning">{{ spaced(x) }}</pf-badge>
                          }
                        </div>
                        <p class="mt-1.5 text-[12.5px] text-fg-muted">{{ f.explanation }}</p>
                        @if (f.proposal_quote) {
                          <blockquote class="quote mt-2 line-clamp-3 text-[13px]">{{ f.proposal_quote }}</blockquote>
                        }
                      </td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
          }
        </pf-card>

        <!-- Wallets -->
        <pf-card>
          <pf-card-header title="Wallet completion" [description]="r.wallets.explanation">
            <svg icon lucideWallet class="size-4 text-fg-subtle" aria-hidden="true"></svg>
          </pf-card-header>
          <pf-card-body class="grid gap-6 sm:grid-cols-2">
            @for (row of walletRows(); track row.label) {
              <div>
                <div class="mb-1.5 flex justify-between text-[13px]">
                  <span class="font-medium">{{ row.label }}</span>
                  <span class="num text-fg-muted">{{ row.k.complete }} of {{ row.k.wallets }} complete ({{ round(row.k.completion_rate * 100) }}%)</span>
                </div>
                <pf-meter [value]="row.k.complete" [max]="row.k.wallets > 1 ? row.k.wallets : 1" tone="funding" [label]="row.label + ' wallets complete'" />
                <div class="mt-1 text-[12px] text-fg-subtle">{{ row.k.active }} active. Each needs {{ row.k.min_required }} different {{ row.k.min_required === 1 ? 'team' : 'teams' }} backed.</div>
              </div>
            }
            <div class="text-[13px] text-fg-muted sm:col-span-2">{{ walletNote() }}</div>
          </pf-card-body>
        </pf-card>

        @if (r.low_visibility_teams.length > 0) {
          <pf-card>
            <pf-card-header title="Low-visibility teams" description="These teams asked to be hidden from external investors." />
            <ul class="divide-y divide-line">
              @for (t of r.low_visibility_teams; track t.team.team_id) {
                <li class="px-4 py-3 text-[13.5px] sm:px-5">
                  <span class="font-medium">{{ t.team.name }}</span>
                  <span class="text-fg-muted">{{ t.reason ? ': ' + t.reason : '' }}</span>
                </li>
              }
            </ul>
          </pf-card>
        }
      </div>
    }
  `,
})
export class IntegrityTab {
  readonly campaign = input.required<CampaignDetail>();
  protected readonly money = money;
  protected readonly num = num;
  protected readonly relative = relative;
  protected readonly round = Math.round;
  protected readonly shieldIcon = LucideShieldCheck;
  protected readonly q = injectIntegrity(() => this.campaign().id);
  protected readonly flaggedPairs = computed(() => (this.q.data()?.reciprocity.pairs ?? []).filter((p) => p.flagged));
  protected readonly walletRows = computed(() => {
    const w = this.q.data()?.wallets;
    return w
      ? [
          { label: 'Students', k: w.students },
          { label: 'Investors', k: w.investors },
        ]
      : [];
  });
  protected readonly walletNote = computed(() => {
    const w = this.q.data()?.wallets;
    if (!w) return '';
    if (!w.exclude_incomplete_wallets) return 'Incomplete wallets still count towards scoring.';
    if (w.excluded_wallets > 0) {
      return `${w.excluded_wallets} incomplete ${w.excluded_wallets === 1 ? 'wallet is' : 'wallets are'} left out of scoring, which removes ${money(w.excluded_amount)} from the funding signal.`;
    }
    return 'Incomplete wallets are left out of scoring, and every wallet is complete, so nothing is excluded.';
  });

  protected spaced(value: string): string {
    return value.replace(/_/g, ' ');
  }
}
