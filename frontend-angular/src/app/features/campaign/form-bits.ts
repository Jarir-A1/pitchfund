import { ChangeDetectionStrategy, Component, booleanAttribute, input, model } from '@angular/core';
import { cn } from '../../core/utils';
import { Field, Input, InputGroup } from '../../ui/field';

/** A whole-number field. Non-digits are dropped while typing; `prefix`/`suffix` sit inside the box. */
@Component({
  selector: 'pf-number-field',
  imports: [Field, Input, InputGroup],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-field [label]="label()" [hint]="hint()" [error]="error()" [htmlFor]="inputId()">
      <pf-input-group [leading]="!!prefix()" [trailing]="!!suffix()" class="max-w-[220px]">
        @if (prefix()) {
          <span leading class="text-[13px]">{{ prefix() }}</span>
        }
        <input
          pfInput
          class="num"
          [id]="inputId()"
          inputmode="numeric"
          [value]="value()"
          [invalid]="!!error()"
          [disabled]="disabled()"
          [attr.aria-describedby]="error() ? inputId() + '-error' : hint() ? inputId() + '-hint' : null"
          (input)="onInput($event)"
        />
        @if (suffix()) {
          <span trailing class="pr-2 text-[12.5px] text-fg-subtle">{{ suffix() }}</span>
        }
      </pf-input-group>
    </pf-field>
  `,
})
export class NumberField {
  readonly inputId = input.required<string>();
  readonly label = input.required<string>();
  readonly hint = input<string | null | undefined>();
  readonly error = input<string | null | undefined>();
  readonly prefix = input<string | undefined>();
  readonly suffix = input<string | undefined>();
  readonly max = input<number | undefined>();
  readonly disabled = input(false, { transform: booleanAttribute });
  readonly value = model('');

  protected onInput(e: Event): void {
    const el = e.target as HTMLInputElement;
    const cleaned = el.value.replace(/[^\d]/g, '').slice(0, String(this.max() ?? 99999999).length);
    if (cleaned !== el.value) el.value = cleaned;
    this.value.set(cleaned);
  }
}

/** A list of exclusive options, each with a one-line explanation. */
@Component({
  selector: 'pf-choice-list',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'grid gap-2', role: 'radiogroup', '[attr.aria-label]': 'label()' },
  template: `
    @for (o of options(); track o.value) {
      @let on = o.value === value();
      <button type="button" role="radio" [attr.aria-checked]="on" [disabled]="disabled()" (click)="value.set(o.value)" [class]="optionClass(on)">
        <span [class]="on ? 'mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border border-primary' : 'mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border border-line-strong'" aria-hidden="true">
          @if (on) {
            <span class="size-2 rounded-full bg-primary"></span>
          }
        </span>
        <span class="min-w-0">
          <span class="block text-[13.5px] font-medium text-fg">{{ o.label }}</span>
          <span class="mt-0.5 block text-[12.5px] leading-snug text-fg-muted">{{ o.hint }}</span>
        </span>
      </button>
    }
  `,
})
export class ChoiceList<T extends string = string> {
  readonly label = input.required<string>();
  readonly value = model.required<T>();
  readonly options = input.required<{ value: T; label: string; hint: string }[]>();
  readonly disabled = input(false, { transform: booleanAttribute });

  protected optionClass(on: boolean): string {
    return cn(
      'flex items-start gap-3 rounded-[var(--r)] border px-3.5 py-3 text-left transition-colors disabled:opacity-60',
      on ? 'border-primary bg-primary-soft' : 'border-line bg-surface hover:bg-surface-2',
    );
  }
}

export const FORM_BITS = [NumberField, ChoiceList] as const;
