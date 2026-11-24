import { ChangeDetectionStrategy, Component, booleanAttribute, computed, inject, input, output, signal } from '@angular/core';
import { LucideCheck, LucideCopy, LucideInfo } from '@lucide/angular';
import { errorMessage } from '../../core/api';
import { ToastService } from '../../core/toast';
import { cn } from '../../core/utils';
import { Button } from '../../ui/button';
import { Card, CardBody, CardHeader } from '../../ui/card';
import { Notice, Skeleton } from '../../ui/feedback';

/** A code or link with a copy button next to it. */
@Component({
  selector: 'pf-copy-chip',
  imports: [LucideCheck, LucideCopy],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'contents' },
  template: `
    <button type="button" (click)="copy()" [class]="classes()" [attr.aria-label]="'Copy ' + label()">
      <span class="truncate">{{ value() }}</span>
      @if (done()) {
        <svg lucideCheck class="size-3.5 text-success" aria-hidden="true"></svg>
      } @else {
        <svg lucideCopy class="size-3.5 text-fg-subtle" aria-hidden="true"></svg>
      }
    </button>
  `,
})
export class CopyChip {
  private readonly toast = inject(ToastService);
  readonly value = input.required<string>();
  readonly label = input.required<string>();
  readonly mono = input(true, { transform: booleanAttribute });
  protected readonly done = signal(false);
  protected readonly classes = computed(() =>
    cn(
      'inline-flex h-7 max-w-full items-center gap-1.5 rounded-[var(--r)] border border-line bg-surface px-2 text-[12.5px] text-fg hover:bg-surface-3',
      this.mono() && 'font-mono',
    ),
  );

  protected async copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(this.value());
      this.toast.success(`${this.label()} copied to the clipboard.`);
      this.done.set(true);
      setTimeout(() => this.done.set(false), 1600);
    } catch {
      this.toast.error('Could not copy. Select the text and copy it by hand.');
    }
  }
}

@Component({
  selector: 'pf-query-error',
  imports: [Notice, Button],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-notice tone="danger" [title]="title()">
      {{ message() }}
      @if (retryable()) {
        <button action pfButton size="sm" variant="secondary" (click)="retry.emit()">Try again</button>
      }
    </pf-notice>
  `,
})
export class QueryError {
  readonly error = input<unknown>();
  readonly title = input('We could not load this');
  readonly retryable = input(true, { transform: booleanAttribute });
  readonly retry = output<void>();
  protected readonly message = computed(() => errorMessage(this.error()));
}

@Component({
  selector: 'pf-panel-skeleton',
  imports: [Skeleton],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block space-y-3', 'aria-busy': 'true', 'aria-label': 'Loading' },
  template: `
    @for (i of items(); track i) {
      <pf-skeleton class="h-12 w-full" />
    }
  `,
})
export class PanelSkeleton {
  readonly rows = input(4);
  protected readonly items = computed(() => Array.from({ length: this.rows() }, (_, i) => i));
}

/** A small label above a block of controls inside a card. Optional `description` slot. */
@Component({
  selector: 'pf-group',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class:
      'grid gap-4 border-b border-line py-5 first:pt-0 last:border-b-0 last:pb-0 lg:grid-cols-[240px_minmax(0,1fr)] lg:gap-8',
  },
  template: `
    <div>
      <h3 class="text-[14px] font-semibold">{{ title() }}</h3>
      @if (description()) {
        <p class="mt-1 text-[13px] leading-relaxed text-fg-muted">{{ description() }}</p>
      }
    </div>
    <div class="min-w-0 space-y-4"><ng-content /></div>
  `,
})
export class Group {
  readonly title = input.required<string>();
  readonly description = input<string | null | undefined>();
}

/** A side card with guidance text. */
@Component({
  selector: 'pf-help',
  imports: [Card, CardHeader, CardBody, LucideInfo],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header [title]="title()"><svg icon lucideInfo class="size-4 text-fg-subtle" aria-hidden="true"></svg></pf-card-header>
      <pf-card-body class="space-y-2 text-[13px] leading-relaxed text-fg-muted"><ng-content /></pf-card-body>
    </pf-card>
  `,
})
export class Help {
  readonly title = input.required<string>();
}

/** A card with a title, description and a stack of fields. */
@Component({
  selector: 'pf-panel',
  imports: [Card, CardHeader, CardBody],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-card>
      <pf-card-header [title]="title()" [description]="description()" />
      <pf-card-body class="space-y-5"><ng-content /></pf-card-body>
    </pf-card>
  `,
})
export class Panel {
  readonly title = input.required<string>();
  readonly description = input<string | null | undefined>();
}
