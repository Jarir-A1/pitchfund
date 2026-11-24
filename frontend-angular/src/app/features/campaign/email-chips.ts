import { ChangeDetectionStrategy, Component, ElementRef, booleanAttribute, computed, input, model, signal, viewChild } from '@angular/core';
import { LucideX } from '@lucide/angular';
import { cn } from '../../core/utils';
import { Field, uid } from '../../ui/field';

const EMAIL = /^[^\s@,;]+@[^\s@,;]+\.[^\s@,;]+$/;

export function isEmail(value: string): boolean {
  return EMAIL.test(value);
}

/**
 * Type or paste emails. Enter, comma, semicolon, space or leaving the field turns the text into a chip.
 * Backspace on an empty field removes the last chip. The first chip is marked as the team lead.
 */
@Component({
  selector: 'pf-email-chips',
  imports: [Field, LucideX],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-field [label]="label()" [hint]="hintText()" [error]="error()" [htmlFor]="inputId">
      <div (click)="focus()" [class]="boxClass()">
        @for (email of value(); track email; let i = $index) {
          @let ok = isEmail(email);
          <span [class]="chipClass(ok)">
            <span class="truncate">{{ email }}</span>
            @if (markLead() && i === 0) {
              <span class="rounded-[3px] bg-primary-soft px-1 text-[10.5px] font-semibold uppercase tracking-wide text-link">Lead</span>
            }
            @if (!ok) {
              <span class="sr-only"> (not a valid email)</span>
            }
            <button
              type="button"
              (click)="$event.stopPropagation(); remove(email)"
              class="inline-flex size-5 items-center justify-center rounded-[3px] text-fg-subtle hover:bg-line hover:text-fg"
              [attr.aria-label]="'Remove ' + email"
            >
              <svg lucideX class="size-3"></svg>
            </button>
          </span>
        }
        <input
          #box
          [id]="inputId"
          [value]="draft()"
          (input)="draft.set($any($event.target).value)"
          (keydown)="onKeyDown($event)"
          (paste)="onPaste($event)"
          (blur)="commit(draft())"
          [attr.placeholder]="value().length ? '' : placeholder()"
          [disabled]="value().length >= max()"
          autocomplete="off"
          inputmode="email"
          class="min-w-[160px] flex-1 border-0 bg-transparent py-0.5 text-[14px] text-fg outline-none placeholder:text-fg-subtle"
          [attr.aria-describedby]="error() ? inputId + '-error' : inputId + '-hint'"
        />
      </div>
    </pf-field>
  `,
})
export class EmailChips {
  private readonly box = viewChild<ElementRef<HTMLInputElement>>('box');
  readonly value = model<string[]>([]);
  readonly label = input.required<string>();
  readonly hint = input<string | undefined>();
  readonly error = input<string | null | undefined>();
  readonly max = input(10);
  readonly markLead = input(false, { transform: booleanAttribute });
  readonly placeholder = input('name@university.edu');
  protected readonly inputId = uid('emails');
  protected readonly draft = signal('');
  protected readonly isEmail = isEmail;

  protected readonly hintText = computed(
    () => this.hint() ?? `Press Enter or comma after each email. ${this.markLead() ? 'The first email is the team lead. ' : ''}Up to ${this.max()}.`,
  );
  protected readonly boxClass = computed(() =>
    cn(
      'flex min-h-9 flex-wrap items-center gap-1.5 rounded-[var(--r)] border bg-surface px-2 py-1.5 shadow-1',
      'focus-within:border-focus focus-within:ring-[3px] focus-within:ring-focus/20',
      this.error() ? 'border-danger' : 'border-line-strong',
    ),
  );

  protected chipClass(ok: boolean): string {
    return cn(
      'inline-flex h-6 max-w-full items-center gap-1 rounded-[var(--r-sm)] border pl-2 pr-0.5 text-[12.5px]',
      ok ? 'border-line bg-surface-3 text-fg' : 'border-danger-line bg-danger-soft text-danger',
    );
  }

  protected focus(): void {
    this.box()?.nativeElement.focus();
  }

  protected commit(raw: string): void {
    const parts = raw
      .split(/[\s,;]+/)
      .map((p) => p.trim().toLowerCase())
      .filter(Boolean);
    if (!parts.length) return;
    const next = [...this.value()];
    for (const p of parts) if (!next.includes(p) && next.length < this.max()) next.push(p);
    this.value.set(next);
    this.draft.set('');
  }

  protected remove(email: string): void {
    this.value.set(this.value().filter((v) => v !== email));
    this.focus();
  }

  protected onKeyDown(e: KeyboardEvent): void {
    if (e.key === 'Enter' || e.key === ',') {
      e.preventDefault();
      this.commit(this.draft());
    } else if (e.key === 'Backspace' && this.draft() === '' && this.value().length) {
      this.value.set(this.value().slice(0, -1));
    }
  }

  protected onPaste(e: ClipboardEvent): void {
    const text = e.clipboardData?.getData('text') ?? '';
    if (/[\s,;]/.test(text.trim())) {
      e.preventDefault();
      this.commit(text);
    }
  }
}
