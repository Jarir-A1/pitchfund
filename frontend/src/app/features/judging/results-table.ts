import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LucideChevronRight } from '@lucide/angular';
import { money, num } from '../../core/format';
import { AWARD_OPTIONS, injectJudgingMutation, judgingApi, type AwardLabel, type ProposalRow } from '../../core/queries/judging';
import { ToastService } from '../../core/toast';
import { AwardBadge, Badge } from '../../ui/badge';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { TABLE } from '../../ui/data';
import { Input } from '../../ui/field';
import { TeamMark } from '../../ui/identity';

export function sortProposals(rows: ProposalRow[]): ProposalRow[] {
  return [...rows].sort((a, b) => {
    const ra = a.final_rank ?? a.ai_proposed_rank ?? 999;
    const rb = b.final_rank ?? b.ai_proposed_rank ?? 999;
    if (ra !== rb) return ra - rb;
    return (b.composite_score ?? -1) - (a.composite_score ?? -1);
  });
}

@Component({
  selector: 'pf-complete-badge',
  imports: [Badge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    @let r = row();
    @if (r.no_submission) {
      <pf-badge tone="danger">No proposal</pf-badge>
    } @else if (r.escalations > 0) {
      <pf-badge tone="warning">{{ r.escalations }} to mark</pf-badge>
    } @else if (!r.is_complete) {
      <pf-badge tone="warning">Incomplete</pf-badge>
    } @else {
      <pf-badge tone="success">Complete</pf-badge>
    }
  `,
})
export class CompleteBadge {
  readonly row = input.required<ProposalRow>();
}

@Component({
  selector: 'pf-results-table',
  imports: [RouterLink, LucideChevronRight, AwardBadge, Card, CardBody, CardHeader, ...TABLE, Input, TeamMark, CompleteBadge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header
        title="Results"
        [description]="
          editable()
            ? 'The AI proposes awards from the scores. You decide the final award. Moving an award to another team takes it from its current holder.'
            : 'Proposed and final awards for every team.'
        "
      />
      <pf-card-body class="!p-0">
        <div pfTableWrap>
          <table pfTable>
            <caption class="sr-only">Teams ranked by composite score with proposed and final awards</caption>
            <thead>
              <tr>
                <th pfTh numeric class="w-12">Rank</th>
                <th pfTh>Team</th>
                <th pfTh numeric>Rubric</th>
                <th pfTh numeric>Funding</th>
                <th pfTh numeric>Composite</th>
                <th pfTh>AI proposed</th>
                <th pfTh>Final award</th>
                <th pfTh>Status</th>
                <th pfTh><span class="sr-only">Review</span></th>
              </tr>
            </thead>
            <tbody>
              @for (row of sorted(); track row.team_id) {
                @let href = '/lecturer/campaigns/' + campaignId() + '/judging/' + row.team_id;
                <tr pfTr>
                  <td pfTd numeric class="text-fg-muted">{{ row.final_rank ?? row.ai_proposed_rank ?? '—' }}</td>
                  <td pfTd>
                    <a [routerLink]="href" class="inline-flex items-center gap-2.5 font-medium text-fg hover:text-link">
                      <pf-team-mark [name]="row.team_name" [code]="row.team_code" size="sm" />
                      <span>{{ row.team_name }}<span class="ml-1.5 text-[12px] font-normal text-fg-subtle">{{ row.team_code }}</span></span>
                    </a>
                  </td>
                  <td pfTd numeric>{{ row.rubric_score === null ? '—' : num(row.rubric_score, 1) }}</td>
                  <td pfTd numeric>{{ money(row.funding_total) }}</td>
                  <td pfTd numeric class="font-medium">{{ row.composite_score === null ? '—' : num(row.composite_score * 100, 1) }}</td>
                  <td pfTd>
                    <div class="flex flex-wrap gap-1">
                      <pf-award-badge [award]="row.ai_proposed_award" />
                      @if (row.funding_prize_rank === 1 && row.ai_proposed_award !== 'funding_prize') {
                        <pf-award-badge award="funding_prize" />
                      }
                    </div>
                  </td>
                  <td pfTd>
                    @if (editable()) {
                      <select
                        pfInput
                        class="!h-8 w-[150px] !text-[13px]"
                        [attr.aria-label]="'Final award for ' + row.team_name"
                        [disabled]="setAward.isPending()"
                        (change)="choose(row, $any($event.target))"
                      >
                        <option value="" [selected]="!row.final_award">No award</option>
                        @for (o of options(); track o.value) {
                          <option [value]="o.value" [selected]="o.value === row.final_award">{{ o.label }}</option>
                        }
                      </select>
                    } @else {
                      <pf-award-badge [award]="row.final_award" />
                    }
                  </td>
                  <td pfTd><pf-complete-badge [row]="row" /></td>
                  <td pfTd class="text-right">
                    <a [routerLink]="href" class="inline-flex items-center gap-0.5 text-[13px] font-medium text-link hover:underline" [attr.aria-label]="'Review ' + row.team_name">
                      Review<svg lucideChevronRight class="size-3.5" aria-hidden="true"></svg>
                    </a>
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      </pf-card-body>
    </pf-card>
  `,
})
export class ResultsTable {
  private readonly toast = inject(ToastService);
  readonly campaignId = input.required<string>();
  readonly rows = input.required<ProposalRow[]>();
  readonly editable = input(false);
  readonly scoringMode = input.required<string>();
  protected readonly money = money;
  protected readonly num = num;
  protected readonly sorted = computed(() => sortProposals(this.rows()));
  protected readonly options = computed(() => AWARD_OPTIONS.filter((o) => o.value !== 'funding_prize' || this.scoringMode() === 'separate_prize'));

  protected readonly setAward = injectJudgingMutation(
    () => this.campaignId(),
    (api, v: { row: ProposalRow; award: AwardLabel | null }) =>
      judgingApi.setAward(api, this.campaignId(), v.row.team_id, { final_award: v.award, adjustment_note: v.row.adjustment_note }),
    { success: 'Award updated.' },
  );

  protected choose(row: ProposalRow, select: HTMLSelectElement): void {
    const award = (select.value || null) as AwardLabel | null;
    const current = award ? this.rows().find((r) => r.final_award === award) : undefined;
    this.setAward.mutate(
      { row, award },
      {
        onSuccess: () => {
          if (current && current.team_id !== row.team_id) this.toast.message(`${current.team_name} no longer holds this award.`);
        },
        // The server said no (the mutation already toasts why). The <select> still shows the
        // rejected choice and Angular will not repaint it, so put the saved value back.
        onError: () => {
          select.value = row.final_award ?? '';
        },
      },
    );
  }
}
