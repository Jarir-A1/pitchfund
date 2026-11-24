import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { LucidePlay } from '@lucide/angular';
import { num } from '../../core/format';
import { injectBlindMarking, type EvaluationSummary } from '../../core/queries/judging';
import { Badge } from '../../ui/badge';
import { Button } from '../../ui/button';
import { KV, TABLE } from '../../ui/data';
import { Notice } from '../../ui/feedback';
import { Field, Input } from '../../ui/field';
import { BarChart, ScatterChart, type BarRow, type BarSeries, type ScatterPoint } from './charts';
import { STUDY_PARTS, injectStartStudy, pText, statText } from './parts';

const SERIES_COLOURS = ['var(--primary)', 'var(--ai)', 'var(--funding)'];

/* ----------------------------------------------------------------------------- consistency */

@Component({
  selector: 'pf-consistency-section',
  imports: [...STUDY_PARTS, ...TABLE, Badge, Button, Notice, Field, Input, BarChart, LucidePlay],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-study-section
      title="Consistency"
      description="Judges the same proposals many times to see whether the scores stay put (NFR4)."
      failure="any proposal's score for a criterion moves by more than one rubric band between repeats."
    >
      <form actions class="flex items-end gap-2" (submit)="$event.preventDefault(); valid() && run.start({ repeats: n() })">
        <pf-field label="Repeats per condition" htmlFor="repeats">
          <input pfInput id="repeats" type="number" min="1" max="10" class="!h-9 !w-24" [value]="repeats()" [invalid]="!valid()" (input)="repeats.set($any($event.target).value)" />
        </pf-field>
        <button pfButton type="submit" [loading]="run.mutation.isPending()" [disabled]="!summary().can_start_studies || !valid()"><svg lucidePlay></svg>Run study</button>
      </form>
      <pf-start-problem [summary]="summary()" />
      @if (latest(); as latest) {
        <div class="flex flex-wrap items-center gap-2 text-[13px] text-fg-muted">
          <pf-study-date [at]="latest.created_at" />
          <span>Model {{ latest.model }}</span>
          @if (!latest.complete) {
            <pf-badge tone="ai" live>Still running</pf-badge>
          }
        </div>
        @if (latest.note) {
          <pf-notice tone="info">{{ latest.note }}</pf-notice>
        }
        @if (temperatureIgnored()) {
          <pf-notice tone="warning" title="Temperature is not supported by this model">
            Reasoning models ignore the temperature setting, so the two conditions are really the same condition run twice.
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
                {{ cond.temperature === null ? 'default temperature' : 'temperature ' + cond.temperature }}, {{ cond.completed_runs }} completed runs
              </span>
              <pf-pass-badge [pass]="cond.failing_criteria.length === 0 && cond.criteria.length > 0" passLabel="Meets NFR4" [failLabel]="'Fails on ' + cond.failing_criteria.join(', ')" />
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
                      <td pfTd><pf-pass-badge [pass]="k.passes_nfr4" /></td>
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
        <p class="text-[13.5px] text-fg-muted">No consistency study yet. The study runs the Judge at temperature 0.0 and 0.7, so it takes a few minutes.</p>
      }
    </pf-study-section>
  `,
})
export class ConsistencySection {
  readonly cid = input.required<string>();
  readonly summary = input.required<EvaluationSummary>();
  protected readonly num = num;
  protected readonly statText = statText;
  protected readonly repeats = signal('5');
  protected readonly n = computed(() => Number(this.repeats()));
  protected readonly valid = computed(() => Number.isInteger(this.n()) && this.n() >= 1 && this.n() <= 10);
  protected readonly run = injectStartStudy<{ repeats: number }>(() => this.cid(), 'consistency', 'The consistency study');
  protected readonly studies = computed(() => [...this.summary().consistency].sort((a, b) => b.created_at.localeCompare(a.created_at)));
  protected readonly latest = computed(() => this.studies()[0] ?? null);
  protected readonly temperatureIgnored = computed(() => this.latest()?.conditions.some((c) => !c.temperature_applied) ?? false);

  /** Chart: mean SD of repeated scores, per criterion, one bar per temperature condition. */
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
    return worst
      ? `The least stable criterion is ${worst.code} under ${worst.cond}, where repeated scores differ by about ${num(worst.sd, 2)} points on average. Smaller bars mean steadier scores.`
      : 'There are not enough repeated scores to measure spread yet.';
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
  imports: [...STUDY_PARTS, ...KV, Badge, Button, Field, Input, LucidePlay],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-study-section
      title="Order bias"
      description="Judges the proposals in several random orders to check that a proposal's place in the queue does not change its score (NFR5)."
      failure="the position of a proposal in the batch is significantly related to its score (Spearman p below 0.05)."
    >
      <form actions class="flex items-end gap-2" (submit)="$event.preventDefault(); valid() && run.start({ permutations: n() })">
        <pf-field label="Different orders" htmlFor="perms">
          <input pfInput id="perms" type="number" min="2" max="5" class="!h-9 !w-24" [value]="perms()" [invalid]="!valid()" (input)="perms.set($any($event.target).value)" />
        </pf-field>
        <button pfButton type="submit" [loading]="run.mutation.isPending()" [disabled]="!summary().can_start_studies || !valid()"><svg lucidePlay></svg>Run study</button>
      </form>
      <pf-start-problem [summary]="summary()" />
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
        <p class="text-[13.5px] text-fg-muted">No order study yet.</p>
      }
    </pf-study-section>
  `,
})
export class OrderSection {
  readonly cid = input.required<string>();
  readonly summary = input.required<EvaluationSummary>();
  protected readonly statText = statText;
  protected readonly pText = pText;
  protected readonly perms = signal('3');
  protected readonly n = computed(() => Number(this.perms()));
  protected readonly valid = computed(() => Number.isInteger(this.n()) && this.n() >= 2 && this.n() <= 5);
  protected readonly run = injectStartStudy<{ permutations: number }>(() => this.cid(), 'order-probe', 'The order study');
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
  imports: [...STUDY_PARTS, ...KV, ...TABLE, Badge, Button, Field, Input, ScatterChart, LucidePlay],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-study-section
      title="Length bias"
      description="Judges one proposal three ways (original, padded with filler, trimmed) to check that length alone does not raise the score."
      failure="padding a proposal with filler raises its score, shown by a significant positive slope across proposals (p below 0.05)."
    >
      <form actions class="flex items-end gap-2" (submit)="$event.preventDefault(); pick() && run.start({ submission_id: pick() })">
        <pf-field label="Proposal to test" htmlFor="len-pick">
          <select pfInput id="len-pick" class="!h-9 !w-auto min-w-44 max-w-full"(change)="pick.set($any($event.target).value)">
            <option value="" [selected]="!pick()">Choose a proposal</option>
            @for (s of blind.data()?.submissions ?? []; track s.submission_id) {
              <option [value]="s.submission_id" [selected]="s.submission_id === pick()">{{ s.label }}{{ s.word_count ? ' (' + num(s.word_count) + ' words)' : '' }}</option>
            }
          </select>
        </pf-field>
        <button pfButton type="submit" [loading]="run.mutation.isPending()" [disabled]="!summary().can_start_studies || !pick()"><svg lucidePlay></svg>Run study</button>
      </form>
      <pf-start-problem [summary]="summary()" />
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
          Padding changed the score by <strong class="num text-fg">{{ change(latest.padded_change) }}</strong> points. Trimming changed it by
          <strong class="num text-fg">{{ change(latest.trimmed_change) }}</strong> points.
        </p>
        <pf-note-line [note]="latest.note" />
      } @else {
        <p class="text-[13.5px] text-fg-muted">No length study yet. Choose a proposal and run the study.</p>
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
  readonly cid = input.required<string>();
  readonly summary = input.required<EvaluationSummary>();
  protected readonly num = num;
  protected readonly statText = statText;
  protected readonly pText = pText;
  protected readonly kind = KIND;
  protected readonly blind = injectBlindMarking(this.cid, () => this.summary().can_start_studies);
  protected readonly pick = signal('');
  protected readonly run = injectStartStudy<{ submission_id: string }>(() => this.cid(), 'length-probe', 'The length study');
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
