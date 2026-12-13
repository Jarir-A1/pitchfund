import { ChangeDetectionStrategy, Component, booleanAttribute, computed, input, signal } from '@angular/core';
import { LucideSave } from '@lucide/angular';
import { errorMessage } from '../../core/api';
import { num } from '../../core/format';
import { injectBlindMarking, injectJudgingMutation } from '../../core/queries/judging';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { Meter, TABLE } from '../../ui/data';
import { Notice, Skeleton } from '../../ui/feedback';
import { Input } from '../../ui/field';

type Mark = { submission_id: string; criterion_id: string; score: number };
const markKey = (s: string, c: string) => `${s}:${c}`;

/**
 * The lecturer marks every proposal against the rubric WITHOUT seeing any AI score, quotation
 * or team name ("Proposal 1", "Proposal 2", in a fixed shuffled order). The Agreement check
 * then compares these marks with the AI's.
 */
@Component({
  selector: 'pf-blind-marking',
  imports: [Button, Card, CardBody, CardHeader, Meter, ...TABLE, Input, Notice, Skeleton, LucideSave],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header
        title="Blind marking"
        description="Give your own score for each criterion of each proposal. AI scores and team names are hidden, so your marks stay independent."
      />
      <pf-card-body class="space-y-3">
        @if (blind.isLoading()) {
          <pf-skeleton class="h-40 w-full" />
        } @else if (blind.data(); as data) {
          <pf-meter [value]="data.marked_items" [max]="data.total_items > 1 ? data.total_items : 1" label="Blind marking progress">
            <span value>{{ data.marked_items }} of {{ data.total_items }} scores marked</span>
          </pf-meter>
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
        } @else {
          <pf-notice tone="neutral">{{ blind.isError() ? errorMessage(blind.error()) : 'Blind marking is not available yet.' }}</pf-notice>
        }
      </pf-card-body>
    </pf-card>
  `,
})
export class BlindMarkingPanel {
  readonly cid = input.required<string>();
  readonly readOnly = input(false, { transform: booleanAttribute });
  protected readonly num = num;
  protected readonly errorMessage = errorMessage;
  protected readonly blind = injectBlindMarking(this.cid);
  protected readonly edits = signal<Record<string, string>>({});
  protected readonly error = signal<string | null>(null);
  protected readonly dirty = computed(() => Object.keys(this.edits()).length > 0);
  protected readonly save = injectJudgingMutation(
    () => this.cid(),
    (api, marks: Mark[]) => api.put(`/campaigns/${this.cid()}/evaluation/marks`, { marks }),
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

  protected onSave(): void {
    const data = this.blind.data();
    if (!data) return;
    this.error.set(null);
    const marks: Mark[] = [];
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
