import {
  ChangeDetectionStrategy,
  Component,
  Directive,
  ElementRef,
  afterNextRender,
  afterRenderEffect,
  booleanAttribute,
  computed,
  inject,
  input,
  model,
  output,
  viewChild,
} from '@angular/core';
import { LucideCheck } from '@lucide/angular';
import { cn } from '../core/utils';
import { slidingIndicator } from './indicator';

let nextId = 0;
/** A unique id for wiring labels to controls (React's useId). */
export function uid(prefix = 'pf'): string {
  nextId += 1;
  return `${prefix}-${nextId}`;
}

const CONTROL =
  'w-full rounded-[10px] border border-line-strong bg-surface px-3 text-[14px] text-fg shadow-1 ' +
  'placeholder:text-fg-subtle transition-[border-color,box-shadow] duration-150 ' +
  'hover:border-fg-subtle focus:outline-none focus:border-focus focus:ring-[3px] focus:ring-focus/20 ' +
  'disabled:cursor-not-allowed disabled:bg-surface-3 disabled:text-fg-subtle ' +
  'aria-[invalid=true]:border-danger aria-[invalid=true]:focus:ring-danger/20';

const SELECT_ARROW =
  "h-9 cursor-pointer appearance-none bg-[length:16px] bg-[right_10px_center] bg-no-repeat pr-9 " +
  "bg-[url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%238d96a5' stroke-width='2'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E\")]";

/** Label + control + hint + error, wired together for screen readers. Optional `aside` slot. */
@Component({
  selector: 'pf-field',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block space-y-1.5' },
  template: `
    @if (label()) {
      <div class="flex items-baseline justify-between gap-2">
        <label [attr.for]="htmlFor()" class="text-[13px] font-medium text-fg">
          {{ label() }}
          @if (required()) {
            <span class="ml-0.5 text-danger" aria-hidden="true">*</span>
          }
        </label>
        <span class="text-[12px] text-fg-subtle empty:hidden"><ng-content select="[aside]" /></span>
      </div>
    }
    <ng-content />
    @if (error()) {
      <p class="text-[12.5px] font-medium text-danger" role="alert" [attr.id]="htmlFor() ? htmlFor() + '-error' : null">{{ error() }}</p>
    } @else if (hint()) {
      <p class="text-[12.5px] text-fg-subtle" [attr.id]="htmlFor() ? htmlFor() + '-hint' : null">{{ hint() }}</p>
    }
  `,
})
export class Field {
  readonly label = input<string | null | undefined>();
  readonly hint = input<string | null | undefined>();
  readonly error = input<string | null | undefined>();
  readonly required = input(false, { transform: booleanAttribute });
  readonly htmlFor = input<string | undefined>();

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  /** What this field last added to a control's aria-describedby, so it can be swapped or removed. */
  private added: { control: HTMLElement; token: string } | null = null;

  constructor() {
    // Points the control (found by the id in `htmlFor`) at the message shown below it, so a screen
    // reader reads the hint or the error with the control. The control's id is never changed and
    // describedby ids that a component set itself are kept.
    afterRenderEffect(() => {
      const id = this.htmlFor();
      const token = id ? (this.error() ? `${id}-error` : this.hint() ? `${id}-hint` : null) : null;
      const found = id ? this.host.ownerDocument.getElementById(id) : null;
      const control = found && this.host.contains(found) ? found : null;
      if (this.added?.control === control && this.added?.token === token) return;
      if (this.added) this.describe(this.added.control, this.added.token, false);
      this.added = control && token ? { control, token } : null;
      if (this.added) this.describe(control!, token!, true);
    });
  }

  private describe(control: HTMLElement, token: string, on: boolean): void {
    const tokens = (control.getAttribute('aria-describedby') ?? '').split(/\s+/).filter((t) => t && t !== token);
    if (on) tokens.push(token);
    if (tokens.length > 0) control.setAttribute('aria-describedby', tokens.join(' '));
    else control.removeAttribute('aria-describedby');
  }
}

/**
 * Wraps an <input pfInput> with an icon or text in front (`leading` slot) or a button
 * after it (`trailing` slot).
 */
@Component({
  selector: 'pf-input-group',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'relative block' },
  template: `
    <span class="pointer-events-none absolute inset-y-0 left-3 flex items-center text-fg-subtle empty:hidden [&_svg]:size-4"><ng-content select="[leading]" /></span>
    <ng-content />
    <span class="absolute inset-y-0 right-1 flex items-center empty:hidden"><ng-content select="[trailing]" /></span>
  `,
})
export class InputGroup {
  readonly leading = input(true, { transform: booleanAttribute });
  readonly trailing = input(false, { transform: booleanAttribute });
}

/** Styles a native <input>, <textarea> or <select>. `[invalid]` sets aria-invalid. */
@Directive({
  selector: 'input[pfInput], textarea[pfInput], select[pfInput]',
  host: { '[class]': 'classes()', '[attr.aria-invalid]': 'invalid() || null' },
})
export class Input {
  private readonly el = inject(ElementRef<HTMLElement>).nativeElement as HTMLElement;
  private readonly group = inject(InputGroup, { optional: true });
  readonly invalid = input(false, { transform: booleanAttribute });

  constructor() {
    if (this.el.tagName === 'TEXTAREA' && !this.el.hasAttribute('rows')) this.el.setAttribute('rows', '4');
  }

  protected readonly classes = computed(() => {
    const tag = this.el.tagName;
    if (tag === 'TEXTAREA') return cn(CONTROL, 'py-2 leading-relaxed');
    if (tag === 'SELECT') return cn(CONTROL, SELECT_ARROW);
    return cn(CONTROL, 'h-9', this.group?.leading() && 'pl-9', this.group?.trailing() && 'pr-10');
  });
}

@Component({
  selector: 'pf-checkbox',
  imports: [LucideCheck],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex items-start gap-2.5' },
  template: `
    <span class="relative mt-[2px] inline-flex size-4 shrink-0">
      <input
        type="checkbox"
        [id]="inputId"
        [checked]="checked()"
        [disabled]="disabled()"
        (change)="checked.set($any($event.target).checked)"
        class="peer size-4 cursor-pointer appearance-none rounded-[5px] border border-line-strong bg-surface transition-colors duration-150 checked:border-primary checked:bg-primary disabled:cursor-not-allowed disabled:opacity-50"
      />
      <svg lucideCheck class="pointer-events-none absolute inset-0 m-auto hidden size-3 text-on-fill peer-checked:block" [strokeWidth]="3" aria-hidden="true"></svg>
    </span>
    <label [attr.for]="inputId" class="cursor-pointer select-none text-[13.5px] leading-snug">
      <span class="text-fg">{{ label() }}<ng-content /></span>
      @if (description()) {
        <span class="block text-[12.5px] text-fg-muted">{{ description() }}</span>
      }
    </label>
  `,
})
export class Checkbox {
  readonly checked = model(false);
  readonly label = input<string>('');
  readonly description = input<string | null | undefined>();
  readonly disabled = input(false, { transform: booleanAttribute });
  readonly id = input<string | undefined>();
  private readonly autoId = uid('cb');
  get inputId(): string {
    return this.id() ?? this.autoId;
  }
}

@Component({
  selector: 'pf-switch',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'flex items-start justify-between gap-4' },
  template: `
    <label [attr.for]="switchId" class="cursor-pointer select-none text-[13.5px] leading-snug">
      <span class="font-medium text-fg">{{ label() }}</span>
      @if (description()) {
        <span class="mt-0.5 block text-[12.5px] text-fg-muted">{{ description() }}</span>
      }
      <span class="mt-0.5 block text-[12.5px] text-fg-muted empty:hidden"><ng-content select="[description]" /></span>
    </label>
    <button
      type="button"
      role="switch"
      [id]="switchId"
      [attr.aria-checked]="checked()"
      [disabled]="disabled()"
      (click)="toggle()"
      [class]="checked() ? 'relative mt-0.5 inline-flex h-[22px] w-10 shrink-0 cursor-pointer items-center rounded-full border border-transparent transition-colors duration-200 disabled:opacity-50 bg-primary shadow-[inset_0_1px_2px_rgba(0,0,0,0.18)]' : 'relative mt-0.5 inline-flex h-[22px] w-10 shrink-0 cursor-pointer items-center rounded-full border border-transparent transition-colors duration-200 disabled:opacity-50 bg-line-strong shadow-[inset_0_1px_2px_rgba(0,0,0,0.12)]'"
    >
      <span [class]="checked() ? 'block size-[18px] rounded-full bg-white shadow-[0_1px_3px_rgba(15,23,42,0.3)] transition-transform duration-200 ease-[var(--ease-spring)] translate-x-[19px]' : 'block size-[18px] rounded-full bg-white shadow-[0_1px_3px_rgba(15,23,42,0.3)] transition-transform duration-200 ease-[var(--ease-spring)] translate-x-px'"></span>
    </button>
  `,
})
export class Switch {
  readonly checked = model(false);
  readonly label = input.required<string>();
  readonly description = input<string | null | undefined>();
  readonly disabled = input(false, { transform: booleanAttribute });
  /** When true, a click only asks for the change (the requested output); the parent decides and updates checked. */
  readonly controlled = input(false, { transform: booleanAttribute });
  readonly requested = output<boolean>();
  protected readonly switchId = uid('sw');

  protected toggle(): void {
    const next = !this.checked();
    if (this.controlled()) this.requested.emit(next);
    else this.checked.set(next);
  }
}

/** Segmented control for 2-4 exclusive options (filters, modes): a glass track with a sliding thumb. */
@Component({
  selector: 'pf-segmented',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'glass-track relative inline-flex rounded-[12px] p-[3px]', role: 'radiogroup', '[attr.aria-label]': 'label()' },
  template: `
    <span #thumb class="pf-indicator glass-thumb rounded-[9px]" aria-hidden="true"></span>
    @for (o of options(); track o.value) {
      <button
        type="button"
        role="radio"
        [attr.aria-checked]="value() === o.value"
        (click)="value.set(o.value)"
        [class]="optionClass(o.value)"
      >
        {{ o.label }}
      </button>
    }
  `,
})
export class Segmented<T extends string = string> {
  readonly value = model.required<T>();
  readonly options = input.required<{ value: T; label: string }[]>();
  readonly label = input.required<string>();
  readonly size = input<'sm' | 'md'>('md');
  private readonly thumb = viewChild<ElementRef<HTMLElement>>('thumb');
  private readonly hostEl = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  constructor() {
    slidingIndicator({
      container: () => this.hostEl,
      indicator: () => this.thumb()?.nativeElement,
      active: (host) => host.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]'),
      track: () => [this.value(), this.options(), this.size()],
    });
  }

  protected optionClass(v: T): string {
    return cn(
      'relative z-[1] rounded-[9px] px-3 font-medium transition-colors duration-150',
      this.size() === 'sm' ? 'h-7 text-[12.5px]' : 'h-8 text-[13px]',
      this.value() === v ? 'text-fg' : 'text-fg-muted hover:text-fg',
    );
  }
}

@Component({
  selector: 'pf-kbd',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class:
      'rounded-[5px] border border-line-strong bg-surface-2 px-1 py-px font-mono text-[11px] text-fg-muted shadow-[0_1px_0_var(--line-strong)]',
  },
  template: `<ng-content />`,
})
export class Kbd {}

/**
 * Focuses the element once it is on screen (the HTML autofocus attribute only works on page load).
 * Inside a dialog the CDK focus trap decides the first focus; cdkFocusInitial tells it to pick
 * this element instead of the dialog's first button.
 */
@Directive({ selector: '[pfAutofocus]', host: { '[attr.cdkFocusInitial]': 'pfAutofocus() ? "" : null' } })
export class Autofocus {
  readonly pfAutofocus = input(true, { transform: booleanAttribute });
  constructor() {
    const el = inject(ElementRef<HTMLElement>).nativeElement as HTMLElement;
    afterNextRender(() => {
      if (this.pfAutofocus()) el.focus();
    });
  }
}
