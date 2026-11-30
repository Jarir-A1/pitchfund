import { ChangeDetectionStrategy, Component, computed, input, model, signal } from '@angular/core';
import { LucideCoins, LucideMegaphone, LucideShieldCheck, LucideTrophy } from '@lucide/angular';
import { errorMessage } from '../../core/api';
import { money, num } from '../../core/format';
import { injectJudgingMutation, judgingApi, type JudgingOverview, type ProposalRow, type ResultsOut } from '../../core/queries/judging';
import { cn } from '../../core/utils';
import { AwardBadge, Badge, type BadgeTone } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { Stat } from '../../ui/data';
import { Dialog } from '../../ui/dialog';
import { Notice } from '../../ui/feedback';
import { Checkbox } from '../../ui/field';
import { sortProposals } from './results-table';

type Entry = ResultsOut['podium'][number];

const PODIUM_STYLE: Record<string, { label: string; height: string; box: string; badge: BadgeTone }> = {
  '1st': { label: '1st place', height: 'min-h-[148px]', box: 'border-award-line bg-award-soft', badge: 'award' },
  '2nd': { label: '2nd place', height: 'min-h-[120px]', box: 'border-line bg-silver-soft', badge: 'silver' },
  '3rd': { label: '3rd place', height: 'min-h-[104px]', box: 'border-line bg-bronze-soft', badge: 'bronze' },
};

/** Published podium: 2nd, 1st, 3rd (left to right) and the funding prize beside it. */
@Component({
  selector: 'pf-podium',
  imports: [Card, CardBody, CardHeader, Badge, LucideTrophy, LucideCoins],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header title="Published awards" description="This is what students and investors see.">
        <svg icon lucideTrophy class="size-4 text-award"></svg>
      </pf-card-header>
      <pf-card-body class="space-y-4">
        @if (order().length === 0) {
          <p class="text-[13.5px] text-fg-muted">No awards were given.</p>
        } @else {
          <ol class="grid grid-cols-1 items-end gap-3 sm:grid-cols-3" aria-label="Podium">
            @for (e of order(); track e.award) {
              @let s = style[e.award];
              <li [class]="stepClass(e.award)">
                <pf-badge [tone]="s.badge" class="self-start"><svg lucideTrophy></svg>{{ s.label }}</pf-badge>
                <p class="mt-2 text-[15px] font-semibold leading-snug">{{ e.display_name }}</p>
                <p class="num mt-0.5 text-[12.5px] text-fg-muted">{{ entryLine(e) }}</p>
              </li>
            }
          </ol>
        }
        @if (prize(); as p) {
          <div class="flex items-center gap-3 rounded-[var(--r-lg)] border border-funding-line bg-funding-soft px-4 py-3">
            <svg lucideCoins class="size-5 text-funding" aria-hidden="true"></svg>
            <div class="min-w-0">
              <div class="text-[12px] font-medium uppercase tracking-[0.04em] text-fg-subtle">Funding prize</div>
              <div class="text-[14.5px] font-semibold">{{ p.display_name }}</div>
            </div>
            @if (p.funding_total != null) {
              <span class="num ml-auto text-[14px] font-semibold text-funding">{{ money(p.funding_total) }}</span>
            }
          </div>
        }
      </pf-card-body>
    </pf-card>
  `,
})
export class Podium {
  readonly podium = input.required<ResultsOut['podium']>();
  protected readonly style = PODIUM_STYLE;
  protected readonly money = money;
  protected readonly order = computed(() =>
    ['2nd', '1st', '3rd'].map((a) => this.podium().find((p) => p.award === a)).filter((e): e is Entry => !!e),
  );
  protected readonly prize = computed(() => this.podium().find((p) => p.award === 'funding_prize') ?? null);

  protected stepClass(award: string): string {
    const s = PODIUM_STYLE[award];
    return cn('flex flex-col justify-end rounded-[var(--r-lg)] border p-4', s.height, s.box);
  }

  protected entryLine(e: Entry): string {
    const parts: string[] = [];
    if (e.composite_score !== null && e.composite_score !== undefined) parts.push(`Score ${num(e.composite_score * 100, 1)}`);
    if (e.funding_total !== null && e.funding_total !== undefined) parts.push(`${money(e.funding_total)} raised`);
    return parts.join(' · ');
  }
}

/**
 * "Where each score came from": one stacked bar per team, rubric part and funding part,
 * with the numbers printed beside it so the bars never carry the meaning alone.
 */
@Component({
  selector: 'pf-score-composition',
  imports: [Card, CardBody, CardHeader],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @if (rows().length > 0) {
      <pf-card>
        <pf-card-header title="Where each score came from" [description]="description()" />
        <pf-card-body class="space-y-3.5">
          <ul class="flex flex-wrap gap-x-5 gap-y-1 text-[12.5px] text-fg-muted" aria-label="Legend">
            <li class="flex items-center gap-1.5"><span class="size-2.5 rounded-[2px] bg-primary" aria-hidden="true"></span> Rubric score</li>
            @if (graded()) {
              <li class="flex items-center gap-1.5"><span class="size-2.5 rounded-[2px] bg-funding" aria-hidden="true"></span> Funding signal</li>
            }
          </ul>
          <ul class="space-y-3">
            @for (r of rows(); track r.team_id) {
              <li class="grid grid-cols-[88px_minmax(0,1fr)] items-center gap-x-3 gap-y-1 sm:grid-cols-[130px_minmax(0,1fr)_170px]">
                <span class="truncate text-[13px] font-medium" [title]="r.team_name">{{ r.team_name }}</span>
                <div class="flex h-3.5 overflow-hidden rounded-[3px] bg-surface-3" role="img" [attr.aria-label]="r.label">
                  <div class="h-full bg-primary" [style.width.%]="r.rubricWidth"></div>
                  @if (graded()) {
                    <div class="h-full bg-funding" [style.width.%]="r.fundingWidth"></div>
                  }
                </div>
                <span class="num col-span-2 text-[12.5px] text-fg-muted sm:col-span-1 sm:text-right">
                  {{ num(r.rubric, 1) }}{{ graded() ? ' + ' + num(r.funding, 1) : '' }} = <strong class="font-semibold text-fg">{{ num(r.rubric + r.funding, 1) }}</strong>
                </span>
              </li>
            }
          </ul>
        </pf-card-body>
      </pf-card>
    }
  `,
})
export class ScoreComposition {
  readonly overview = input.required<JudgingOverview>();
  protected readonly num = num;
  protected readonly graded = computed(() => this.overview().scoring_mode === 'graded');
  protected readonly description = computed(() => {
    const o = this.overview();
    return this.graded()
      ? `The composite is ${num(o.rubric_weight * 100)}% rubric and ${num(o.funding_weight * 100)}% funding. Each bar shows how many of the 100 points came from each part.`
      : 'Funding does not change the grade in this campaign. The composite is the rubric score only. Funding decides the separate funding prize.';
  });
  protected readonly rows = computed(() => {
    const o = this.overview();
    const graded = this.graded();
    const rw = graded ? o.rubric_weight : 1;
    const fw = graded ? o.funding_weight : 0;
    return sortProposals(o.proposals)
      .filter((r) => r.composite_score !== null)
      .map((r) => {
        const rubric = rw * (r.r_norm ?? 0) * 100;
        const funding = fw * (r.f_norm ?? 0) * 100;
        const rubricWidth = Math.min(rubric, 100);
        return {
          team_id: r.team_id,
          team_name: r.team_name,
          rubric,
          funding,
          rubricWidth,
          fundingWidth: Math.min(funding, 100 - rubricWidth),
          label: `${r.team_name}: rubric ${num(rubric, 1)} points${graded ? `, funding ${num(funding, 1)} points` : ''}`,
        };
      });
  });
}

@Component({
  selector: 'pf-trust-card',
  imports: [Card, CardBody, CardHeader, Stat, Notice, LucideShieldCheck],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let t = trust();
    <pf-card>
      <pf-card-header title="Trust checks" description="How well the AI's quotations held up when the database re-checked them.">
        <svg icon lucideShieldCheck class="size-4 text-success"></svg>
      </pf-card-header>
      <pf-card-body class="space-y-4">
        <div class="grid grid-cols-2 gap-x-4 gap-y-4">
          <pf-stat size="sm" label="Passed first time" [value]="t.first_attempt_pass_rate === null ? '—' : num(t.first_attempt_pass_rate * 100) + '%'" hint="Quotes that matched on the first attempt" />
          <pf-stat size="sm" label="Verified" [value]="num(t.verified)" tone="funding" hint="Scores with matching quotes" />
          <pf-stat size="sm" label="Escalated" [value]="num(t.escalated)" [tone]="t.escalated ? 'danger' : 'default'" [hint]="num(t.unresolved_escalations) + ' still to mark'" />
          <pf-stat size="sm" label="Citations checked" [value]="num(t.citations_checked)" [hint]="num(t.total_attempts) + ' attempts in total'" />
        </div>
        @if (t.unresolved_escalations > 0) {
          <pf-notice tone="warning" title="Some criteria need your mark">
            The AI could not find a verifiable quotation for {{ t.unresolved_escalations }} {{ t.unresolved_escalations === 1 ? 'criterion' : 'criteria' }}. Open a team and use
            Mark manually before you publish.
          </pf-notice>
        }
      </pf-card-body>
    </pf-card>
  `,
})
export class TrustCard {
  readonly trust = input.required<NonNullable<JudgingOverview['trust']>>();
  protected readonly num = num;
}

@Component({
  selector: 'pf-publish-dialog',
  imports: [Dialog, Button, AwardBadge, Checkbox, Notice, LucideMegaphone],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <pf-dialog
      [open]="open()"
      (openChange)="close($event)"
      [dismissible]="!publish.isPending()"
      title="Confirm and publish the awards"
      description="Publishing shows these awards to every student and investor in the campaign."
    >
      <div class="space-y-4">
        @if (awarded().length === 0) {
          <pf-notice tone="warning">No team has a final award yet. Choose the awards in the results table first.</pf-notice>
        } @else {
          <ul class="divide-y divide-line rounded-[var(--r-lg)] border border-line">
            @for (r of awarded(); track r.team_id) {
              <li class="flex items-center justify-between gap-3 px-3.5 py-2.5 text-[13.5px]">
                <span class="font-medium">{{ r.team_name }}</span>
                <pf-award-badge [award]="r.final_award" />
              </li>
            }
          </ul>
        }
        @if (integrityFlags() > 0) {
          <pf-notice tone="warning">
            The integrity report has {{ integrityFlags() }} {{ integrityFlags() === 1 ? 'item' : 'items' }} to review. Check them before you publish.
          </pf-notice>
        }
        <pf-checkbox
          [(checked)]="ack"
          label="I have read the integrity report"
          description="This is recorded in the audit log. You can still revise the results later, with a reason."
        />
        <!-- The toast is easy to miss behind a dialog, so a failure is also written here. -->
        @if (publish.isError()) {
          <pf-notice tone="danger" title="The results were not published">{{ errorText() }}</pf-notice>
        }
      </div>
      <ng-container footer>
        <button pfButton variant="ghost" [disabled]="publish.isPending()" (click)="close(false)">Cancel</button>
        <button pfButton [disabled]="!ack() || awarded().length === 0" [loading]="publish.isPending()" (click)="doPublish()">
          <svg lucideMegaphone></svg>Publish results
        </button>
      </ng-container>
    </pf-dialog>
  `,
})
export class PublishDialog {
  readonly campaignId = input.required<string>();
  readonly rows = input.required<ProposalRow[]>();
  readonly open = model(false);
  readonly integrityFlags = input(0);
  protected readonly ack = signal(false);
  protected readonly awarded = computed(() => sortProposals(this.rows()).filter((r) => r.final_award));
  protected readonly publish = injectJudgingMutation(
    () => this.campaignId(),
    (api) => judgingApi.publish(api, this.campaignId()),
    { success: 'Results published. Students and investors can now see them.' },
  );

  protected readonly errorText = computed(() => errorMessage(this.publish.error()));

  protected close(next: boolean): void {
    if (!next) {
      this.ack.set(false);
      this.publish.reset();
    }
    this.open.set(next);
  }

  protected doPublish(): void {
    this.publish.mutate(undefined, { onSuccess: () => this.close(false) });
  }
}
