import { ChangeDetectionStrategy, Component, booleanAttribute, input, model, signal } from '@angular/core';
import { LucideEye, LucideEyeOff, LucideKeyRound } from '@lucide/angular';
import { Autofocus, Input, InputGroup } from '../../ui/field';

export const PASSWORD_HINT = 'At least 8 characters, with letters and numbers.';

/** Local check that mirrors the server rule, so people see the problem before submitting. */
export function passwordProblem(p: string): string | null {
  if (p.length < 8) return 'Use at least 8 characters.';
  if (!/[a-zA-Z]/.test(p) || !/\d/.test(p)) return 'Use a mix of letters and numbers.';
  return null;
}

/** Password field with a show/hide toggle. */
@Component({
  selector: 'pf-password-input',
  imports: [Autofocus, Input, InputGroup, LucideKeyRound, LucideEye, LucideEyeOff],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-input-group trailing>
      <svg leading lucideKeyRound></svg>
      <input
        pfInput
        [id]="inputId()"
        [type]="show() ? 'text' : 'password'"
        [attr.autocomplete]="autocomplete()"
        [attr.placeholder]="placeholder()"
        [pfAutofocus]="autofocus()"
        [invalid]="invalid()"
        [value]="value()"
        (input)="value.set($any($event.target).value)"
      />
      <button
        trailing
        type="button"
        (click)="show.set(!show())"
        class="inline-flex size-8 items-center justify-center rounded-[var(--r)] text-fg-subtle hover:text-fg"
        [attr.aria-label]="show() ? 'Hide password' : 'Show password'"
      >
        @if (show()) {
          <svg lucideEyeOff class="size-4"></svg>
        } @else {
          <svg lucideEye class="size-4"></svg>
        }
      </button>
    </pf-input-group>
  `,
})
export class PasswordInput {
  readonly value = model('');
  readonly inputId = input.required<string>();
  readonly invalid = input(false, { transform: booleanAttribute });
  readonly autocomplete = input('current-password');
  readonly placeholder = input<string | undefined>();
  readonly autofocus = input(false, { transform: booleanAttribute });
  protected readonly show = signal(false);
}
