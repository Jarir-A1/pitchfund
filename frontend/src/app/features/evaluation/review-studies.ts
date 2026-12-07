import { ChangeDetectionStrategy, Component, booleanAttribute, computed, input, signal } from '@angular/core';
import { LucideSave } from '@lucide/angular';
import { errorMessage } from '../../core/api';
import { money, num } from '../../core/format';
import {
  injectBlindMarking,
  injectCitationSample,
  injectJudgingMutation,
  type CitationSampleItem,
  type CitationVerdict,
  type EvaluationSummary,
} from '../../core/queries/judging';
import { Badge, type BadgeTone } from '../../ui/badge';
import { Button } from '../../ui/button';
import { Meter, Stat, TABLE } from '../../ui/data';
import { Notice, Skeleton } from '../../ui/feedback';
import { Input, Segmented } from '../../ui/field';
import { HighlightedText, QuoteBlock } from '../../ui/quote';
import { NoteLine, StudySection, pText, statText, type StatValue } from './parts';

/* ----------------------------------------------------------------------------- citations */

const VERDICTS: { value: CitationVerdict; label: string }[] = [
  { value: 'supports', label: 'Supports' },
  { value: 'partial', label: 'Partly supports' },
  { value: 'does_not_support', label: 'Does not support' },
];

const rate = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `${num(v * 100, 1)}%`);

@Component({
  selector: 'pf-audit-item',
  imports: [Button, QuoteBlock, HighlightedText],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block space-y-3 py-4 first:pt-0 last:pb-0' },
  template: `
    @let i = item();
    <div class="flex flex-wrap items-baseline justify-between gap-2">
      <h4 class="text-[13.5px] font-semibold">{{ i.team_code }}, {{ i.criterion_code }} {{ i.criterion_title }}</h4>
      <span class="num text-[12.5px] text-fg-muted">Scored {{ num(i.score, 1) }} of {{ num(i.max_score) }}</span>
    </div>
    <div class="grid gap-3 xl:grid-cols-2">
      <pf-quote tone="rubric" source="Rubric">{{ i.rubric_quote }}</pf-quote>
      <pf-quote tone="proposal" source="Proposal">{{ i.proposal_quote }}</pf-quote>
    </div>
    <details class="text-[13px]">
      <summary class="cursor-pointer select-none text-fg-muted hover:text-fg">Read it in context</summary>
      <div class="mt-2 rounded-[var(--r)] border border-line bg-surface px-3 py-2.5">
        <pf-highlighted-text [text]="i.context.text" [ranges]="[{ start: i.context.quote_start, end: i.context.quote_end }]" />
      </div>
    </details>
    <div role="group" [attr.aria-label]="'Does this quotation support the score for ' + i.team_code + ' ' + i.criterion_code + '?'" class="flex flex-wrap items-center gap-2">
      <span class="text-[13px] text-fg-muted">Does the proposal quote support the score?</span>
      @for (v of verdicts; track v.value) {
        <button
          pfButton
          size="sm"
          variant="secondary"
          [attr.aria-pressed]="i.verdict === v.value"
          [disabled]="readOnly() || audit.isPending()"
          [class]="i.verdict === v.value ? '!border-primary !bg-primary-soft !text-link' : ''"
          (click)="audit.mutate(v.value)"
        >
          {{ v.label }}
        </button>
      }
    </div>
  `,
})
export class AuditItem {
  readonly cid = input.required<string>();
  readonly item = input.required<CitationSampleItem>();
  readonly readOnly = input(false, { transform: booleanAttribute });
  protected readonly num = num;
  protected readonly verdicts = VERDICTS;
  protected readonly audit = injectJudgingMutation(
    () => this.cid(),
    (api, verdict: CitationVerdict) => api.post(`/judge-scores/${this.item().score_id}/citation-audit`, { verdict }),
    { success: 'Verdict saved.' },
  );
}

@Component({
  selector: 'pf-citation-section',
  imports: [StudySection, NoteLine, Button, Meter, Stat, Segmented, Notice, Skeleton, AuditItem],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let c = summary().citations;
    <pf-study-section
      title="Citation accuracy"
      description="Checks that the quotations the AI cites are real (automated) and that they really support the score (your audit)."
    >
      @if (!c.run_id) {
        <p class="text-[13.5px] text-fg-muted">There is no official judging run yet, so there are no citations to check.</p>
      } @else {
        @if (c.run_is_stale) {
          <pf-notice tone="warning">The run behind these figures is out of date because investing reopened.</pf-notice>
        }
        <div class="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-4">
          <pf-stat size="sm" label="Criteria judged" [value]="num(c.tasks)" />
          <pf-stat size="sm" label="Passed first time" [value]="rate(c.first_attempt_pass_rate)" />
          <pf-stat size="sm" label="Verified" [value]="rate(c.verified_share)" tone="funding" [hint]="num(c.verified) + ' criteria'" />
          <pf-stat size="sm" label="Escalated" [value]="rate(c.escalation_rate)" [tone]="c.escalated ? 'danger' : 'default'" [hint]="num(c.escalated) + ' criteria'" />
        </div>

        <div class="rounded-[var(--r-lg)] border border-line p-4">
          <div class="flex flex-wrap items-baseline justify-between gap-2">
            <h3 class="text-[14px] font-semibold">Manual audit</h3>
            <span class="text-[13px] text-fg-muted"><span class="num">{{ c.audited }}</span> of <span class="num">{{ c.audit_target }}</span> sampled citations audited</span>
          </div>
          <pf-meter class="mt-2" [value]="c.audited" [max]="c.audit_target > 1 ? c.audit_target : 1" tone="primary" size="md" label="Audit progress" />
          <div class="mt-3 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-4">
            <pf-stat size="sm" label="Supports" [value]="num(c.supports)" tone="funding" />
            <pf-stat size="sm" label="Partly" [value]="num(c.partial)" />
            <pf-stat size="sm" label="Does not support" [value]="num(c.does_not_support)" [tone]="c.does_not_support ? 'danger' : 'default'" />
            <pf-stat size="sm" label="Supportive rate" [value]="rate(c.supportive_rate)" hint="Supports out of audited" />
          </div>
          <pf-note-line [note]="c.note" />
        </div>

        @if (c.audit_target === 0) {
          <p class="text-[13.5px] text-fg-muted">No verified citations to audit.</p>
        } @else if (sample.isLoading()) {
          <pf-skeleton class="h-40 w-full" />
        } @else if (sample.isError()) {
          <pf-notice tone="danger">The audit sample could not be loaded.</pf-notice>
        } @else {
          <div>
            <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
              <p class="text-[12.5px] text-fg-subtle">The same random sample is shown every time (seed {{ sample.data()?.seed }}), so your audit can be repeated.</p>
              <pf-segmented label="Show" size="sm" [value]="filter()" (valueChange)="filter.set($event); limit.set(8)" [options]="filterOptions" />
            </div>
            @if (items().length === 0) {
              <p class="py-4 text-center text-[13.5px] text-fg-muted">Every sampled citation has a verdict.</p>
            } @else {
              <ul class="divide-y divide-line">
                @for (i of items().slice(0, limit()); track i.score_id) {
                  <li><pf-audit-item [cid]="cid()" [item]="i" [readOnly]="readOnly()" /></li>
                }
              </ul>
            }
            @if (items().length > limit()) {
              <div class="mt-3 text-center">
                <button pfButton variant="secondary" size="sm" (click)="limit.set(limit() + 8)">Show more ({{ items().length - limit() }} left)</button>
              </div>
            }
          </div>
        }
      }
    </pf-study-section>
  `,
})
export class CitationSection {
  readonly cid = input.required<string>();
  readonly summary = input.required<EvaluationSummary>();
  readonly readOnly = input(false, { transform: booleanAttribute });
  protected readonly num = num;
  protected readonly rate = rate;
  protected readonly filterOptions: { value: 'todo' | 'all'; label: string }[] = [
    { value: 'todo', label: 'To audit' },
    { value: 'all', label: 'All' },
  ];
  protected readonly filter = signal<'todo' | 'all'>('todo');
  protected readonly limit = signal(8);
  protected readonly sample = injectCitationSample(
    this.cid,
    () => !!this.summary().citations.run_id && this.summary().citations.audit_target > 0,
    () => Math.max(this.summary().citations.audit_target, 1),
  );
  protected readonly items = computed(() => (this.sample.data()?.items ?? []).filter((i) => this.filter() === 'all' || !i.verdict));
}

/* ----------------------------------------------------------------------------- agreement */

const markKey = (s: string, c: string) => `${s}:${c}`;

@Component({
  selector: 'pf-agreement-section',
  imports: [StudySection, NoteLine, Badge, Button, Meter, Stat, ...TABLE, Input, Notice, Skeleton, LucideSave],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let a = summary().agreement;
    <pf-study-section
      title="Agreement with a human marker"
      description="You mark the proposals blind: no AI scores and no team names. Then PitchFund compares your marks with the Judge."
    >
      @if (blind.isLoading()) {
        <pf-skeleton class="h-40 w-full" />
      } @else if (blind.data(); as data) {
        <div class="space-y-3">
          <div class="flex flex-wrap items-baseline justify-between gap-2">
            <h3 class="text-[14px] font-semibold">Blind marking grid</h3>
            <span class="text-[13px] text-fg-muted"><span class="num">{{ data.marked_items }}</span> of <span class="num">{{ data.total_items }}</span> scores marked</span>
          </div>
          <pf-meter [value]="data.marked_items" [max]="data.total_items > 1 ? data.total_items : 1" label="Blind marking progress" />
          @if (error()) {
            <pf-notice tone="danger">{{ error() }}</pf-notice>
          }
          <div pfTableWrap class="rounded-[var(--r-lg)] border border-line">
            <table pfTable>
              <caption class="sr-only">Enter your own score for each criterion of each proposal</caption>
              <thead>
                <tr>
                  <th pfTh>Proposal</th>
                  @for (c of data.criteria; track c.id) {
                    <th pfTh numeric [attr.title]="c.title">{{ c.code }} <span class="font-normal normal-case">/ {{ c.max_score }}</span></th>
                  }
                </tr>
              </thead>
              <tbody>
                @for (s of data.submissions; track s.submission_id) {
                  <tr pfTr>
                    <td pfTd class="min-w-[170px] align-top">
                      <div class="font-medium">{{ s.label }}</div>
                      @if (s.word_count) {
                        <div class="num text-[12px] text-fg-subtle">{{ num(s.word_count) }} words</div>
                      }
                      <details class="mt-1 text-[12.5px]">
                        <summary class="cursor-pointer text-link">Read proposal</summary>
                        <div class="mt-2 max-h-72 w-[min(70vw,560px)] overflow-y-auto whitespace-pre-wrap rounded-[var(--r)] border border-line bg-surface p-3 text-[13px] leading-relaxed text-fg-muted">{{ s.proposal_text }}</div>
                      </details>
                    </td>
                    @for (c of data.criteria; track c.id) {
                      <td pfTd class="align-top">
                        <input
                          pfInput
                          [attr.aria-label]="s.label + ', ' + c.code + ' ' + c.title + ', out of ' + c.max_score"
                          type="number"
                          inputmode="decimal"
                          min="0"
                          [max]="c.max_score"
                          step="0.5"
                          class="num !h-8 !w-20 text-right"
                          [value]="valueOf(s.submission_id, c.id, savedMark(s.marks, c.id))"
                          [readOnly]="readOnly()"
                          [disabled]="readOnly()"
                          (input)="edit(s.submission_id, c.id, $any($event.target).value)"
                        />
                      </td>
                    }
                  </tr>
                }
              </tbody>
            </table>
          </div>
          @if (!readOnly()) {
            <div class="flex justify-end">
              <button pfButton [loading]="save.isPending()" [disabled]="!dirty()" (click)="onSave()"><svg lucideSave></svg>Save marks</button>
            </div>
          }
        </div>
      } @else {
        <pf-notice tone="neutral">{{ blind.isError() ? errorMessage(blind.error()) : 'Blind marking is not available yet.' }}</pf-notice>
      }

      <div class="border-t border-line pt-5">
        <h3 class="mb-3 text-[14px] font-semibold">How closely you and the Judge agree</h3>
        @if (!a.available) {
          <p class="text-[13.5px] text-fg-muted">{{ a.note ?? 'Mark some proposals above to see agreement statistics.' }}</p>
        } @else {
          <div class="space-y-4">
            <div class="grid grid-cols-2 gap-x-6 gap-y-5 sm:grid-cols-4">
              <pf-stat size="sm" label="Overall kappa" [value]="statText(a.overall_kappa)" [hint]="a.overall_label" />
              <pf-stat size="sm" label="ICC" [value]="statText(a.icc)" hint="Agreement on scores" />
              <pf-stat
                size="sm"
                label="Ranking (Spearman)"
                [value]="statText(a.ranking)"
                [hint]="rankingHint(a.ranking)"
              />
              <pf-stat size="sm" label="Items compared" [value]="a.paired_items + ' of ' + a.marked_items" hint="Marked by you and judged by AI" />
            </div>
            @if (a.criteria.length > 0) {
              <div pfTableWrap class="rounded-[var(--r-lg)] border border-line">
                <table pfTable>
                  <caption class="sr-only">Agreement per criterion</caption>
                  <thead>
                    <tr>
                      <th pfTh>Criterion</th>
                      <th pfTh numeric>Pairs</th>
                      <th pfTh numeric>Kappa</th>
                      <th pfTh>Strength of agreement</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (k of a.criteria; track k.criterion_id) {
                      <tr pfTr>
                        <td pfTd class="font-medium">{{ k.code }}</td>
                        <td pfTd numeric>{{ k.pairs }}</td>
                        <td pfTd numeric>{{ statText(k.kappa) }}</td>
                        <td pfTd><pf-badge [tone]="kappaTone(k.label)">{{ k.label }}</pf-badge></td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            }
            <p class="text-[12.5px] text-fg-subtle">
              Labels follow Landis and Koch: below 0.20 slight, 0.21 to 0.40 fair, 0.41 to 0.60 moderate, 0.61 to 0.80 substantial, above 0.80 almost perfect.
            </p>
            <pf-note-line [note]="a.note" />
          </div>
        }
      </div>
    </pf-study-section>
  `,
})
export class AgreementSection {
  readonly cid = input.required<string>();
  readonly summary = input.required<EvaluationSummary>();
  readonly readOnly = input(false, { transform: booleanAttribute });
  protected readonly num = num;
  protected readonly statText = statText;
  protected readonly pText = pText;
  protected readonly errorMessage = errorMessage;
  protected readonly blind = injectBlindMarking(this.cid);

  /** The p-value when there is one; otherwise (too few proposals) what rho itself says. */
  protected rankingHint(r: StatValue): string {
    if (r.p_value !== null && r.p_value !== undefined) return 'p ' + pText(r.p_value);
    if (r.value === null || r.value === undefined) return 'Needs two or more proposals';
    if (r.value >= 0.7) return 'Much the same order as the Judge';
    if (r.value <= -0.7) return 'Opposite order to the Judge';
    return 'A different order from the Judge';
  }
  protected readonly edits = signal<Record<string, string>>({});
  protected readonly error = signal<string | null>(null);
  protected readonly dirty = computed(() => Object.keys(this.edits()).length > 0);
  protected readonly save = injectJudgingMutation(
    () => this.cid(),
    (api, marks: { submission_id: string; criterion_id: string; score: number }[]) => api.put(`/campaigns/${this.cid()}/evaluation/marks`, { marks }),
    { success: 'Your marks were saved.', also: () => [['evaluation', this.cid(), 'blind']] },
  );

  protected savedMark(marks: { criterion_id: string; score: number }[], criterionId: string): number | undefined {
    return marks.find((m) => m.criterion_id === criterionId)?.score;
  }

  protected valueOf(sid: string, crit: string, saved: number | undefined): string {
    return this.edits()[markKey(sid, crit)] ?? (saved === undefined ? '' : String(saved));
  }

  protected edit(sid: string, crit: string, value: string): void {
    this.edits.update((p) => ({ ...p, [markKey(sid, crit)]: value }));
  }

  protected kappaTone(label: string): BadgeTone {
    return /almost|substantial/i.test(label) ? 'success' : /moderate/i.test(label) ? 'info' : 'neutral';
  }

  protected onSave(): void {
    const data = this.blind.data();
    if (!data) return;
    this.error.set(null);
    const marks: { submission_id: string; criterion_id: string; score: number }[] = [];
    for (const [k, v] of Object.entries(this.edits())) {
      if (v.trim() === '') continue;
      const [sid, crit] = k.split(':');
      const max = data.criteria.find((c) => c.id === crit)?.max_score ?? 0;
      const n = Number(v);
      if (Number.isNaN(n) || n < 0 || n > max) {
        const label = data.submissions.find((s) => s.submission_id === sid)?.label ?? 'a proposal';
        this.error.set(`Check ${label}: scores must be between 0 and ${max} for that criterion.`);
        return;
      }
      marks.push({ submission_id: sid, criterion_id: crit, score: n });
    }
    if (marks.length === 0) return;
    this.save.mutate(marks, { onSuccess: () => this.edits.set({}), onError: (e: Error) => this.error.set(errorMessage(e)) });
  }
}

/* ----------------------------------------------------------------------------- fairness */

const DIM: Record<string, string> = { language: 'Language background', residency: 'Residency' };
const GROUP: Record<string, string> = {
  english_first: 'English as a first language',
  english_additional: 'English as an additional language',
  domestic: 'Domestic students',
  international: 'International students',
  undeclared: 'Not declared',
  suppressed: 'Hidden (fewer than three teams)',
};

@Component({
  selector: 'pf-fairness-section',
  imports: [StudySection, NoteLine, Badge, ...TABLE, Notice],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    @let f = summary().fairness;
    <pf-study-section title="Fairness" description="Compares average scores and funding between groups of teams, using only the background students chose to share.">
      <pf-notice tone="info" title="Groups are never small enough to identify anyone">
        A comparison appears only when each group has at least {{ f.min_group_teams }} teams. Otherwise it says there is not enough data.
      </pf-notice>
      <div pfTableWrap class="rounded-[var(--r-lg)] border border-line">
        <table pfTable>
          <caption class="sr-only">Mean rubric score and mean funding per group of teams</caption>
          <thead>
            <tr>
              <th pfTh>Measure</th>
              <th pfTh>Group</th>
              <th pfTh numeric>Teams</th>
              <th pfTh numeric>Mean rubric score</th>
              <th pfTh numeric>Mean funding</th>
            </tr>
          </thead>
          <tbody>
            @for (r of f.groups; track r.dimension + '-' + r.group) {
              <tr pfTr>
                <td pfTd class="text-fg-muted">{{ dim[r.dimension] }}</td>
                <td pfTd class="font-medium">{{ group(r.group) }}</td>
                <td pfTd numeric>{{ r.teams }}</td>
                <td pfTd numeric>{{ r.mean_rubric_score === null ? '—' : num(r.mean_rubric_score, 1) }}</td>
                <td pfTd numeric>{{ r.mean_funding === null ? '—' : money(r.mean_funding) }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div>

      <div>
        <h3 class="mb-2 text-[14px] font-semibold">Group comparisons</h3>
        <div pfTableWrap class="rounded-[var(--r-lg)] border border-line">
          <table pfTable>
            <caption class="sr-only">Effect size and significance between groups</caption>
            <thead>
              <tr>
                <th pfTh>Comparison</th>
                <th pfTh numeric>Rubric d</th>
                <th pfTh numeric>Rubric p</th>
                <th pfTh numeric>Funding d</th>
                <th pfTh numeric>Funding p</th>
                <th pfTh>Result</th>
              </tr>
            </thead>
            <tbody>
              @for (c of f.comparisons; track c.dimension + '-' + c.group_a + '-' + c.group_b) {
                @let insufficient = c.rubric_cohens_d.value === null && c.funding_cohens_d.value === null;
                @let differs = (c.rubric_mann_whitney.p_value ?? 1) < 0.05 || (c.funding_mann_whitney.p_value ?? 1) < 0.05;
                <tr pfTr>
                  <td pfTd>
                    <div class="font-medium">{{ group(c.group_a) }} and {{ group(c.group_b) }}</div>
                    <div class="text-[12px] text-fg-subtle">{{ dim[c.dimension] }}</div>
                  </td>
                  <td pfTd numeric>{{ statText(c.rubric_cohens_d) }}</td>
                  <td pfTd numeric>{{ pText(c.rubric_mann_whitney.p_value) }}</td>
                  <td pfTd numeric>{{ statText(c.funding_cohens_d) }}</td>
                  <td pfTd numeric>{{ pText(c.funding_mann_whitney.p_value) }}</td>
                  <td pfTd>
                    @if (insufficient) {
                      <pf-badge [attr.title]="c.note">Insufficient data</pf-badge>
                    } @else {
                      <pf-badge [tone]="differs ? 'warning' : 'success'">{{ differs ? 'Difference found' : 'No clear difference' }}</pf-badge>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <div class="mt-2 space-y-1">
          @for (c of f.comparisons; track c.group_a + '-' + c.group_b) {
            <pf-note-line [note]="c.note" />
          }
        </div>
      </div>
      <p class="text-[12.5px] text-fg-subtle">Cohen's d is the size of the gap in standard deviations. About 0.2 is small, 0.5 medium and 0.8 large.</p>
      <pf-note-line [note]="f.note" />
    </pf-study-section>
  `,
})
export class FairnessSection {
  readonly summary = input.required<EvaluationSummary>();
  protected readonly num = num;
  protected readonly money = money;
  protected readonly statText = statText;
  protected readonly pText = pText;
  protected readonly dim = DIM;
  protected group(v: string): string {
    return GROUP[v] ?? v.replace(/_/g, ' ');
  }
}

/* ----------------------------------------------------------------------------- retrieval */

type BenchRow = {
  model: string;
  window: number;
  overlap: number;
  mode: string;
  recall_at_1: number;
  recall_at_3: number;
  mrr: number;
  text_share_at_3: number;
  chunks_per_proposal: number;
};
type Bench = { rows?: BenchRow[]; best?: BenchRow; queries?: number; embedding_ms_per_chunk?: Record<string, number> } | null;

const MODE: Record<string, string> = { vector: 'Vector', lexical: 'Keyword', hybrid: 'Hybrid' };

@Component({
  selector: 'pf-retrieval-section',
  imports: [StudySection, Badge, ...TABLE],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-study-section
      title="Retrieval benchmark"
      description="Before the Judge scores a criterion, PitchFund finds the most relevant parts of the proposal. This compares ways of finding them."
    >
      @if (rows().length === 0) {
        <p class="text-[13.5px] text-fg-muted">The benchmark has not been run yet. Run it from the backend and its results appear here.</p>
      } @else {
        <div pfTableWrap class="rounded-[var(--r-lg)] border border-line">
          <table pfTable>
            <caption class="sr-only">Retrieval quality for each model, chunk size and search mode</caption>
            <thead>
              <tr>
                <th pfTh>Model</th>
                <th pfTh>Mode</th>
                <th pfTh numeric>Chunk size</th>
                <th pfTh numeric>Overlap</th>
                <th pfTh numeric>Recall at 1</th>
                <th pfTh numeric>Recall at 3</th>
                <th pfTh numeric>MRR</th>
                <th pfTh numeric>Text share at 3</th>
                <th pfTh numeric>Chunks per proposal</th>
              </tr>
            </thead>
            <tbody>
              @for (r of rows(); track $index) {
                @let best = isBest(r);
                <tr pfTr [selected]="best">
                  <td pfTd class="max-w-[240px] truncate" [attr.title]="r.model">
                    @if (r.model === '-') {
                      <span class="text-fg-subtle">No model (keyword search)</span>
                    } @else {
                      {{ r.model }}
                    }
                  </td>
                  <td pfTd>
                    {{ mode[r.mode] ?? r.mode }}
                    @if (best) {
                      <pf-badge tone="primary" class="ml-2">Best</pf-badge>
                    }
                  </td>
                  <td pfTd numeric>{{ r.window }}</td>
                  <td pfTd numeric>{{ r.overlap }}</td>
                  <td pfTd numeric>{{ num(r.recall_at_1, 3) }}</td>
                  <td pfTd numeric>{{ num(r.recall_at_3, 3) }}</td>
                  <td pfTd numeric>{{ num(r.mrr, 3) }}</td>
                  <td pfTd numeric>{{ num(r.text_share_at_3, 3) }}</td>
                  <td pfTd numeric>{{ num(r.chunks_per_proposal, 1) }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p class="text-[12.5px] text-fg-subtle">
          {{ bench()?.queries ?? 0 }} test queries. Recall at 3 is how often the right passage is among the top three results. MRR rewards putting it first. Text
          share at 3 is how much of the proposal the top three results cover, so lower means a tighter search.{{ timing() }}
        </p>
      }
    </pf-study-section>
  `,
})
export class RetrievalSection {
  readonly summary = input.required<EvaluationSummary>();
  protected readonly num = num;
  protected readonly mode = MODE;
  protected readonly bench = computed(() => this.summary().retrieval_benchmark as Bench);
  protected readonly rows = computed(() => this.bench()?.rows ?? []);
  protected readonly timing = computed(() => {
    const ms = this.bench()?.embedding_ms_per_chunk;
    if (!ms) return '';
    return ` Embedding time per chunk: ${Object.entries(ms)
      .map(([m, v]) => `${m.split('/').pop()} ${num(v, 1)} ms`)
      .join(', ')}.`;
  });

  protected isBest(r: BenchRow): boolean {
    const b = this.bench()?.best;
    return !!b && r.model === b.model && r.window === b.window && r.overlap === b.overlap && r.mode === b.mode;
  }
}

