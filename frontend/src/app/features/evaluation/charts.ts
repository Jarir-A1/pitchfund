import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  computed,
  inject,
  input,
  signal,
} from '@angular/core';
import { num } from '../../core/format';

/*
 * Two small SVG charts for the evaluation lab (the React version used Recharts).
 * They draw in real pixels, measured with a ResizeObserver, so text stays crisp at any width.
 * Every chart has a text summary next to it on the page; the bars and dots never carry the
 * meaning alone.
 */

const MARGIN = { top: 12, right: 12, bottom: 40, left: 52 };

/** "Nice" round tick values covering [min, max]. */
function ticks(min: number, max: number, count = 5): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0];
  if (min === max) {
    min -= 1;
    max += 1;
  }
  const raw = (max - min) / count;
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= raw) ?? raw;
  const start = Math.floor(min / step) * step;
  const out: number[] = [];
  for (let v = start; v <= max + step * 0.5; v += step) out.push(Math.round(v * 1e6) / 1e6);
  return out;
}

/** The host element's width in pixels, kept up to date as the layout changes. */
function useWidth(): () => number {
  const el = inject(ElementRef<HTMLElement>).nativeElement as HTMLElement;
  const width = signal(600);
  let observer: ResizeObserver | null = null;
  afterNextRender(() => {
    width.set(el.clientWidth || 600);
    observer = new ResizeObserver((entries) => width.set(Math.max(240, Math.round(entries[0].contentRect.width))));
    observer.observe(el);
  });
  inject(DestroyRef).onDestroy(() => observer?.disconnect());
  return width;
}

export type BarSeries = { label: string; color: string };
export type BarRow = { category: string; values: (number | null)[] };

/** Grouped bar chart: one group per category, one bar per series. */
@Component({
  selector: 'pf-bar-chart',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block w-full' },
  template: `
    @let v = view();
    <svg [attr.width]="v.w" [attr.height]="height()" class="block" role="img" [attr.aria-label]="ariaLabel()">
      @for (t of v.yTicks; track t.value) {
        <line [attr.x1]="m.left" [attr.x2]="v.w - m.right" [attr.y1]="t.y" [attr.y2]="t.y" style="stroke: var(--line)" />
        <text [attr.x]="m.left - 8" [attr.y]="t.y + 4" text-anchor="end" font-size="12" style="fill: var(--fg-muted)">{{ t.label }}</text>
      }
      <line [attr.x1]="m.left" [attr.x2]="v.w - m.right" [attr.y1]="v.base" [attr.y2]="v.base" style="stroke: var(--line-strong)" />
      @for (g of v.groups; track g.category) {
        @for (b of g.bars; track $index) {
          @if (b.h > 0) {
            <rect [attr.x]="b.x" [attr.y]="b.y" [attr.width]="b.w" [attr.height]="b.h" rx="3" [style.fill]="b.color">
              <title>{{ g.category }}, {{ b.series }}: {{ b.text }}</title>
            </rect>
          }
        }
        <text [attr.x]="g.cx" [attr.y]="v.base + 18" text-anchor="middle" font-size="12" style="fill: var(--fg-muted)">{{ g.category }}</text>
      }
      <text [attr.x]="(m.left + v.w - m.right) / 2" [attr.y]="height() - 4" text-anchor="middle" font-size="12" style="fill: var(--fg-subtle)">{{ xLabel() }}</text>
      <text [attr.transform]="'translate(14,' + (m.top + v.base) / 2 + ') rotate(-90)'" text-anchor="middle" font-size="12" style="fill: var(--fg-subtle)">{{ yLabel() }}</text>
    </svg>
    <ul class="mt-1 flex flex-wrap justify-center gap-x-4 gap-y-1 text-[12.5px] text-fg-muted">
      @for (s of series(); track s.label) {
        <li class="flex items-center gap-1.5"><span class="size-2.5 rounded-[2px]" [style.background]="s.color" aria-hidden="true"></span>{{ s.label }}</li>
      }
    </ul>
  `,
})
export class BarChart {
  readonly series = input.required<BarSeries[]>();
  readonly rows = input.required<BarRow[]>();
  readonly xLabel = input('');
  readonly yLabel = input('');
  readonly height = input(240);
  readonly ariaLabel = input('Bar chart');
  protected readonly m = MARGIN;
  private readonly width = useWidth();

  protected readonly view = computed(() => {
    const w = this.width();
    const h = this.height();
    const rows = this.rows();
    const series = this.series();
    const values = rows.flatMap((r) => r.values).filter((v): v is number => v !== null && Number.isFinite(v));
    const max = Math.max(0, ...values);
    const yTicks = ticks(0, max || 1, 4);
    const top = yTicks[yTicks.length - 1] || 1;
    const base = h - MARGIN.bottom;
    const plotH = base - MARGIN.top;
    const y = (v: number) => base - (v / top) * plotH;
    const plotW = w - MARGIN.left - MARGIN.right;
    const groupW = rows.length ? plotW / rows.length : plotW;
    const barW = Math.min(28, (groupW * 0.7) / Math.max(series.length, 1));
    const groups = rows.map((r, gi) => {
      const cx = MARGIN.left + groupW * gi + groupW / 2;
      const start = cx - (barW * series.length) / 2;
      return {
        category: r.category,
        cx,
        bars: series.map((s, si) => {
          const v = r.values[si];
          const value = v === null || v === undefined ? 0 : v;
          return { x: start + si * barW + 1, y: y(value), w: Math.max(barW - 2, 1), h: base - y(value), color: s.color, series: s.label, text: v === null ? 'no data' : num(value, 2) };
        }),
      };
    });
    return { w, base, groups, yTicks: yTicks.map((t) => ({ value: t, y: y(t), label: num(t, top < 2 ? 2 : 0) })) };
  });
}

export type ScatterPoint = { x: number; y: number; label: string };

/** Scatter plot of points, with "auto" axis ranges like Recharts' domain="auto". */
@Component({
  selector: 'pf-scatter-chart',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block w-full' },
  template: `
    @let v = view();
    <svg [attr.width]="v.w" [attr.height]="height()" class="block" role="img" [attr.aria-label]="ariaLabel()">
      @for (t of v.yTicks; track t.value) {
        <line [attr.x1]="m.left" [attr.x2]="v.w - m.right" [attr.y1]="t.p" [attr.y2]="t.p" style="stroke: var(--line)" />
        <text [attr.x]="m.left - 8" [attr.y]="t.p + 4" text-anchor="end" font-size="12" style="fill: var(--fg-muted)">{{ t.label }}</text>
      }
      @for (t of v.xTicks; track t.value) {
        <line [attr.x1]="t.p" [attr.x2]="t.p" [attr.y1]="m.top" [attr.y2]="v.base" style="stroke: var(--line)" />
        <text [attr.x]="t.p" [attr.y]="v.base + 18" text-anchor="middle" font-size="12" style="fill: var(--fg-muted)">{{ t.label }}</text>
      }
      <line [attr.x1]="m.left" [attr.x2]="v.w - m.right" [attr.y1]="v.base" [attr.y2]="v.base" style="stroke: var(--line-strong)" />
      @for (p of v.points; track $index) {
        <circle [attr.cx]="p.cx" [attr.cy]="p.cy" r="5" style="fill: var(--primary)">
          <title>{{ p.label }}</title>
        </circle>
      }
      <text [attr.x]="(m.left + v.w - m.right) / 2" [attr.y]="height() - 4" text-anchor="middle" font-size="12" style="fill: var(--fg-subtle)">{{ xLabel() }}</text>
      <text [attr.transform]="'translate(14,' + (m.top + v.base) / 2 + ') rotate(-90)'" text-anchor="middle" font-size="12" style="fill: var(--fg-subtle)">{{ yLabel() }}</text>
    </svg>
  `,
})
export class ScatterChart {
  readonly points = input.required<ScatterPoint[]>();
  readonly xLabel = input('');
  readonly yLabel = input('');
  readonly height = input(240);
  readonly ariaLabel = input('Scatter chart');
  protected readonly m = MARGIN;
  private readonly width = useWidth();

  protected readonly view = computed(() => {
    const w = this.width();
    const h = this.height();
    const pts = this.points();
    const xs = pts.map((p) => p.x);
    const ys = pts.map((p) => p.y);
    const xTicks = ticks(Math.min(...xs), Math.max(...xs), 5);
    const yTicks = ticks(Math.min(...ys), Math.max(...ys), 4);
    const [x0, x1] = [xTicks[0], xTicks[xTicks.length - 1]];
    const [y0, y1] = [yTicks[0], yTicks[yTicks.length - 1]];
    const base = h - MARGIN.bottom;
    const sx = (v: number) => MARGIN.left + ((v - x0) / (x1 - x0 || 1)) * (w - MARGIN.left - MARGIN.right);
    const sy = (v: number) => base - ((v - y0) / (y1 - y0 || 1)) * (base - MARGIN.top);
    return {
      w,
      base,
      xTicks: xTicks.map((t) => ({ value: t, p: sx(t), label: num(t) })),
      yTicks: yTicks.map((t) => ({ value: t, p: sy(t), label: num(t, Math.abs(y1 - y0) < 5 ? 1 : 0) })),
      points: pts.map((p) => ({ cx: sx(p.x), cy: sy(p.y), label: p.label })),
    };
  });
}
