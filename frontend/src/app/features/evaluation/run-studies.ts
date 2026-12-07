import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { num } from '../../core/format';
import { type EvaluationSummary } from '../../core/queries/judging';
import { Badge } from '../../ui/badge';
import { KV, TABLE } from '../../ui/data';
import { Notice } from '../../ui/feedback';
import { BarChart, ScatterChart, type BarRow, type BarSeries, type ScatterPoint } from './charts';
import { STUDY_PARTS, pText, statText } from './parts';

const SERIES_COLOURS = ['var(--primary)', 'var(--ai)', 'var(--funding)'];

/* ----------------------------------------------------------------------------- consistency */

@Component({
  selector: 'pf-consistency-section',
  imports: [...STUDY_PARTS, ...TABLE, Badge, Notice, BarChart],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-study-section
      title="Consistency"
      description="Judges every proposal several times under the same conditions to test whether the AI Judge gives the same score again."
      failure="a proposal's score for a criterion moves by more than one rubric band between repeated judgements."
    >
      @if (latest(); as latest) {
        <div class="flex flex-wrap items-center gap-2 text-[13px] text-fg-muted">
          <pf-study-date [at]="latest.created_at" />
          <span>Model {{ latest.model }}</span>
          @if (latest.preset) {
            <pf-badge>{{ latest.preset === 'quick' ? 'Quick' : 'Standard' }} preset</pf-badge>
          }
          @if (latest.baseline_run_id) {
            <pf-badge tone="info">Includes the official run</pf-badge>
          }
          @if (!latest.complete) {
            <pf-badge tone="ai" live>Still running</pf-badge>
          }
        </div>
        @if (latest.note) {
          <pf-notice tone="info">{{ latest.note }}</pf-notice>
        }
        @if (temperatureIgnored()) {
          <pf-notice tone="warning" title="This model does not accept a temperature setting">
            The repeated judgements used the provider's default sampling, so the spread shown includes that randomness.
          </pf-notice>
        }
        @if (chartRows().length > 0) {
          <div>
            <pf-bar-chart
              [series]="chartSeries()"
              [rows]="chartRows()"
              xLabel="Criterion"
              yLabel="Mean SD (points)"
              ariaLabel="Bar chart of the mean standard deviation of repeated scores for each criterion"
            />
            <p class="text-[13px] text-fg-muted">{{ chartSummary() }}</p>
          </div>
        }
        @for (cond of latest.conditions; track cond.label) {
          <div class="space-y-2">
            <div class="flex flex-wrap items-center gap-2">
              <h3 class="text-[14px] font-semibold">{{ cond.label }}</h3>
              <span class="text-[12.5px] text-fg-muted">
                {{ cond.completed_runs }} completed {{ cond.completed_runs === 1 ? 'judgement' : 'judgements' }} of every proposal
              </span>
              <pf-pass-badge
                [pass]="cond.completed_runs < 2 ? null : cond.failing_criteria.length === 0 && cond.criteria.length > 0"
                passLabel="Consistent within one band"
                [failLabel]="'Inconsistent on ' + cond.failing_criteria.join(', ')"
              />
            </div>
            <div pfTableWrap class="rounded-[var(--r-lg)] border border-line">
              <table pfTable>
                <caption class="sr-only">Consistency per criterion for {{ cond.label }}</caption>
                <thead>
                  <tr>
                    <th pfTh>Criterion</th>
                    <th pfTh numeric>Proposals</th>
                    <th pfTh numeric>Mean SD</th>
                    <th pfTh numeric>Varied more than one band</th>
                    <th pfTh numeric>ICC</th>
                    <th pfTh>Result</th>
                  </tr>
                </thead>
                <tbody>
                  @for (k of cond.criteria; track k.criterion_id) {
                    <tr pfTr>
                      <td pfTd><span class="font-medium">{{ k.code }}</span>&ngsp;<span class="text-fg-muted">{{ k.title }}</span></td>
                      <td pfTd numeric>{{ k.items }}</td>
                      <td pfTd numeric>{{ k.mean_sd === null ? '—' : num(k.mean_sd, 2) }}</td>
                      <td pfTd numeric>{{ k.share_beyond_one_band === null ? '—' : num(k.share_beyond_one_band * 100) + '%' }}</td>
                      <td pfTd numeric [attr.title]="k.icc.note">{{ statText(k.icc) }}</td>
                      <td pfTd><pf-pass-badge [pass]="k.consistent" passLabel="Consistent" failLabel="Inconsistent" /></td>
                    </tr>
                  }
                </tbody>
              </table>
            </div>
            <pf-note-line [note]="iccNote(cond.criteria)" />
          </div>
        }
        @if (studies().length > 1) {
          <p class="text-[12.5px] text-fg-subtle">Showing the latest of {{ studies().length }} consistency studies.</p>
        }
      } @else {
        <p class="text-[13.5px] text-fg-muted">No results yet. Run the evaluation above to measure consistency.</p>
      }
    </pf-study-section>
  `,
})
export class ConsistencySection {
  readonly summary = input.required<EvaluationSummary>();
  protected readonly num = num;
  protected readonly statText = statText;
  protected readonly studies = computed(() => [...this.summary().consistency].sort((a, b) => b.created_at.localeCompare(a.created_at)));
  protected readonly latest = computed(() => this.studies()[0] ?? null);
  protected readonly temperatureIgnored = computed(() => this.latest()?.conditions.some((c) => !c.temperature_applied) ?? false);

  /** Chart: mean SD of repeated scores, per criterion. */
  protected readonly chartSeries = computed<BarSeries[]>(() =>
    (this.latest()?.conditions ?? []).map((c, i) => ({ label: c.label, color: SERIES_COLOURS[i % SERIES_COLOURS.length] })),
  );
  protected readonly chartRows = computed<BarRow[]>(() => {
    const latest = this.latest();
    if (!latest) return [];
    const codes = Array.from(new Set(latest.conditions.flatMap((c) => c.criteria.map((k) => k.code))));
    return codes.map((code) => ({
      category: code,
      values: latest.conditions.map((c) => c.criteria.find((k) => k.code === code)?.mean_sd ?? null),
    }));
  });
  protected readonly chartSummary = computed(() => {
    const worst = (this.latest()?.conditions ?? [])
      .flatMap((c) => c.criteria.map((k) => ({ cond: c.label, code: k.code, sd: k.mean_sd })))
      .filter((x) => x.sd !== null)
      .sort((a, b) => (b.sd ?? 0) - (a.sd ?? 0))[0];
    if (!worst) return 'There are not enough repeated scores to measure spread yet.';
    if ((worst.sd ?? 0) === 0) return 'Every repeated judgement gave the same score, so no criterion shows any spread.';
    return `The least stable criterion is ${worst.code}, where repeated scores differ by about ${num(worst.sd, 2)} points on average. Smaller bars mean steadier scores.`;
  });

  protected iccNote(criteria: { icc: { note?: string | null } }[]): string | null {
    return criteria.find((k) => k.icc.note)?.icc.note ?? null;
  }
}

/* ----------------------------------------------------------------------------- order */

/** Order bias passes when position in the batch is not significantly related to the score. */
function verdict(stat: { value: number | null; p_value?: number | null }): boolean | null {
  if (stat.value === null || stat.p_value === null || stat.p_value === undefined) return null;
  return stat.p_value >= 0.05;
}

@Component({
  selector: 'pf-order-section',
  imports: [...STUDY_PARTS, ...KV, Badge],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-study-section
      title="Order bias"
      description="Each run of the evaluation judges the proposals in a different order. This tests whether a proposal's place in the queue changes its score."
      failure="the position of a proposal in the batch is significantly related to its score (Spearman p below 0.05)."
    >
      @if (latest(); as latest) {
        <div class="flex flex-wrap items-center gap-2">
          <pf-study-date [at]="latest.created_at" />
          <pf-badge>{{ latest.completed_runs }} runs, {{ latest.distinct_orders }} different orders</pf-badge>
          @if (!latest.complete) {
            <pf-badge tone="ai" live>Still running</pf-badge>
          }
          <pf-pass-badge [pass]="overall()" passLabel="No order bias found" failLabel="Order bias found" />
        </div>
        <div class="grid gap-5 md:grid-cols-2">
          @for (block of blocks(); track block.title) {
            <div>
              <h3 class="mb-2 text-[13px] font-semibold">{{ block.title }}</h3>
              <dl pfKv dense>
                <div pfKvItem label="Spearman rho"><span class="num">{{ statText(block.stat) }}</span></div>
                <div pfKvItem label="p-value"><span class="num">{{ pText(block.stat.p_value) }}</span></div>
                <div pfKvItem label="Pairs compared"><span class="num">{{ block.stat.n ?? 0 }}</span></div>
                <div pfKvItem label="Result"><pf-pass-badge [pass]="block.verdict" /></div>
              </dl>
              <pf-note-line [note]="block.stat.note" />
            </div>
          }
        </div>
        <pf-note-line [note]="latest.note" />
        <p class="text-[12.5px] text-fg-subtle">A rho near 0 means position does not matter. Positive means later proposals score higher, negative means they score lower.</p>
      } @else {
        <p class="text-[13.5px] text-fg-muted">No results yet. Order bias is measured on the runs of the evaluation.</p>
      }
    </pf-study-section>
  `,
})
export class OrderSection {
  readonly summary = input.required<EvaluationSummary>();
  protected readonly statText = statText;
  protected readonly pText = pText;
  protected readonly latest = computed(() => [...this.summary().order].sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null);
  protected readonly blocks = computed(() => {
    const l = this.latest();
    if (!l) return [];
    return [
      { title: 'Position and score', stat: l.position_vs_score, verdict: verdict(l.position_vs_score) },
      { title: 'Position and drift from the average', stat: l.position_vs_deviation, verdict: verdict(l.position_vs_deviation) },
    ];
  });
  protected readonly overall = computed(() => {
    const [a, b] = this.blocks().map((x) => x.verdict);
    if (a === undefined) return null;
    return a === null && b === null ? null : a !== false && b !== false;
  });
}

/* ----------------------------------------------------------------------------- length */

const KIND: Record<string, string> = { original: 'Original', padded: 'Padded with filler', trimmed: 'Trimmed' };

@Component({
  selector: 'pf-length-section',
  imports: [...STUDY_PARTS, ...KV, ...TABLE, Badge, ScatterChart],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-study-section
      title="Length bias"
      description="Judges one proposal of typical length in three versions (original, padded with neutral filler, trimmed) to test whether length alone changes the score."
      failure="padding a proposal with filler raises its score, shown by a significant positive slope across proposals (p below 0.05)."
    >
      @if (latest(); as latest) {
        <div class="flex flex-wrap items-center gap-2">
          <pf-study-date [at]="latest.created_at" />
          @if (latest.team_code) {
            <pf-badge>Proposal from {{ latest.team_code }}</pf-badge>
          }
          @if (!latest.complete) {
            <pf-badge tone="ai" live>Still running</pf-badge>
          }
        </div>
        <div pfTableWrap class="rounded-[var(--r-lg)] border border-line">
          <table pfTable>
            <caption class="sr-only">Scores for the original, padded and trimmed versions of one proposal</caption>
            <thead>
              <tr>
                <th pfTh>Version</th>
                <th pfTh numeric>Words</th>
                <th pfTh numeric>AI score</th>
                <th pfTh numeric>Verified</th>
                <th pfTh numeric>Escalated</th>
              </tr>
            </thead>
            <tbody>
              @for (v of latest.variants; track v.variant_id) {
                <tr pfTr>
                  <td pfTd class="font-medium">{{ kind[v.kind] ?? v.kind }}</td>
                  <td pfTd numeric>{{ num(v.word_count) }}</td>
                  <td pfTd numeric>{{ v.ai_score === null ? '—' : num(v.ai_score, 1) }}</td>
                  <td pfTd numeric>{{ v.verified }}</td>
                  <td pfTd numeric>{{ v.escalated }}</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p class="text-[13px] text-fg-muted">
          @if (latest.trimmed_change === null) {
            Padding changed the score by <strong class="num text-fg">{{ change(latest.padded_change) }}</strong> points. The trimmed version could not be
            compared, because none of its criteria received a verified score.
          } @else {
            Padding changed the score by <strong class="num text-fg">{{ change(latest.padded_change) }}</strong> points. Trimming changed it by
            <strong class="num text-fg">{{ change(latest.trimmed_change) }}</strong> points.
          }
        </p>
        <pf-note-line [note]="latest.note" />
      } @else {
        <p class="text-[13.5px] text-fg-muted">No results yet. Run the evaluation above to measure length bias.</p>
      }

      @if (points().length > 1 || reg().n > 0) {
        <div class="grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(240px,320px)]">
          @if (points().length > 1) {
            <div>
              <pf-scatter-chart [points]="points()" xLabel="Length (words)" yLabel="AI score" ariaLabel="Scatter chart of proposal length in words against AI score" />
              <p class="text-[13px] text-fg-muted">{{ trendText() }}</p>
            </div>
          }
          <div>
            <div class="mb-2 flex items-center gap-2">
              <h3 class="text-[13px] font-semibold">Regression of score on length</h3>
              <pf-pass-badge [pass]="reg().p === null ? null : !biased()" passLabel="No length bias" failLabel="Length bias" />
            </div>
            <dl pfKv dense>
              <div pfKvItem label="Versions"><span class="num">{{ reg().n }}</span></div>
              <div pfKvItem label="Slope per word"><span class="num">{{ statText({ value: reg().slope }, 4) }}</span></div>
              <div pfKvItem label="Correlation r"><span class="num">{{ statText({ value: reg().r }) }}</span></div>
              <div pfKvItem label="p-value"><span class="num">{{ pText(reg().p) }}</span></div>
            </dl>
            <pf-note-line [note]="reg().note" />
          </div>
        </div>
      }
    </pf-study-section>
  `,
})
export class LengthSection {
  readonly summary = input.required<EvaluationSummary>();
  protected readonly num = num;
  protected readonly statText = statText;
  protected readonly pText = pText;
  protected readonly kind = KIND;
  protected readonly studies = computed(() => [...this.summary().length].sort((a, b) => b.created_at.localeCompare(a.created_at)));
  protected readonly latest = computed(() => this.studies()[0] ?? null);
  protected readonly reg = computed(() => this.summary().length_regression);
  protected readonly biased = computed(() => this.reg().p !== null && (this.reg().p as number) < 0.05 && (this.reg().slope ?? 0) > 0);
  protected readonly points = computed<ScatterPoint[]>(() =>
    this.studies().flatMap((s) =>
      s.variants
        .filter((v) => v.ai_score !== null)
        .map((v) => ({ x: v.word_count, y: v.ai_score as number, label: `${KIND[v.kind] ?? v.kind}: ${num(v.word_count)} words, score ${num(v.ai_score, 1)}` })),
    ),
  );
  protected readonly trendText = computed(() => {
    const reg = this.reg();
    if (reg.slope === null) return 'Not enough points to draw a trend yet.';
    return `Across ${reg.n} versions, each extra word changes the AI score by ${num(reg.slope, 3)} points. ${
      this.biased() ? 'The trend is significant, so length is inflating scores.' : 'The trend is not significant.'
    }`;
  });

  protected change(v: number | null): string {
    return v === null ? '—' : `${v > 0 ? '+' : ''}${num(v, 1)}`;
  }
}
