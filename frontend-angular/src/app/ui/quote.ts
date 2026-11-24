import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { LucideQuote } from '@lucide/angular';
import { cn } from '../core/utils';

const RULES = { rubric: 'border-l-primary', proposal: 'border-l-award', brief: 'border-l-info', draft: 'border-l-funding' };

/**
 * A verbatim quotation with its source - the visual unit of "evidence" in PitchFund.
 * Rubric quotes and proposal quotes use different rule colours so a lecturer can tell
 * them apart at a glance (IR Figure 55, award review console). Optional `meta` slot.
 */
@Component({
  selector: 'pf-quote',
  imports: [LucideQuote],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <figure [class]="figureClass()">
      <figcaption class="mb-1 flex items-center gap-1.5 text-[11.5px] font-medium uppercase tracking-[0.05em] text-fg-subtle">
        <svg lucideQuote class="size-3" aria-hidden="true"></svg>
        {{ source() }}
        <span class="ml-auto normal-case tracking-normal text-fg-subtle empty:hidden"><ng-content select="[meta]" /></span>
      </figcaption>
      <blockquote class="quote text-fg"><ng-content /></blockquote>
    </figure>
  `,
})
export class QuoteBlock {
  readonly source = input.required<string>();
  readonly tone = input<keyof typeof RULES>('rubric');
  protected readonly figureClass = computed(() => cn('rounded-r-[var(--r)] border-l-[3px] bg-surface-2 py-2 pl-3 pr-3', RULES[this.tone()]));
}

type Part = { text: string; mark: boolean; label?: string };

/**
 * Shows `text` with the given [start, end) character ranges highlighted. Used to show a
 * quotation in the context of the proposal, located by its stored character offsets.
 * `window` limits the output to the neighbourhood of the highlights.
 */
@Component({
  selector: 'pf-highlighted-text',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block whitespace-pre-wrap text-[13.5px] leading-relaxed text-fg-muted' },
  template: `@if (view().from > 0) {<span class="text-fg-subtle">… </span>}@for (p of view().parts; track $index) {@if (p.mark) {<mark class="evidence" [attr.title]="p.label">{{ p.text }}</mark>} @else {<ng-container>{{ p.text }}</ng-container>}}@if (view().to < text().length) {<span class="text-fg-subtle"> …</span>}`,
})
export class HighlightedText {
  readonly text = input.required<string>();
  readonly ranges = input.required<{ start: number; end: number; label?: string }[]>();
  readonly window = input<number | undefined>();

  protected readonly view = computed(() => {
    const text = this.text();
    const sorted = [...this.ranges()].filter((r) => r.end > r.start).sort((a, b) => a.start - b.start);
    let from = 0;
    let to = text.length;
    const win = this.window();
    if (win && sorted.length) {
      from = Math.max(0, sorted[0].start - win);
      to = Math.min(text.length, sorted[sorted.length - 1].end + win);
      const space = text.lastIndexOf(' ', from);
      if (from > 0 && space > from - 40) from = space + 1;
    }
    const parts: Part[] = [];
    let cursor = from;
    for (const r of sorted) {
      const s = Math.max(r.start, cursor);
      if (s >= to) continue;
      if (s > cursor) parts.push({ text: text.slice(cursor, s), mark: false });
      parts.push({ text: text.slice(s, Math.min(r.end, to)), mark: true, label: r.label });
      cursor = Math.min(r.end, to);
    }
    if (cursor < to) parts.push({ text: text.slice(cursor, to), mark: false });
    return { from, to, parts };
  });
}
