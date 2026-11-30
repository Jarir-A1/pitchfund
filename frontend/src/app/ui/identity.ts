import { ChangeDetectionStrategy, Component, booleanAttribute, computed, input } from '@angular/core';
import { cn, hashIndex, initials } from '../core/utils';

const SIZES = {
  xs: 'size-6 text-[10px]',
  sm: 'size-7 text-[11px]',
  md: 'size-9 text-[12.5px]',
  lg: 'size-12 text-[15px]',
  xl: 'size-16 text-[20px]',
};
export type IdentitySize = keyof typeof SIZES;

/** Person avatar: initials on a neutral tile. */
@Component({
  selector: 'pf-avatar',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class]': 'classes()', 'aria-hidden': 'true' },
  template: `{{ text() }}`,
})
export class Avatar {
  readonly name = input.required<string>();
  readonly size = input<IdentitySize>('md');
  protected readonly text = computed(() => initials(this.name()));
  protected readonly classes = computed(() =>
    cn(
      'inline-flex shrink-0 select-none items-center justify-center rounded-full border border-line bg-linear-to-b from-surface to-surface-3 font-semibold text-fg-muted',
      SIZES[this.size()],
    ),
  );
}

/**
 * Team identity mark: a solid tile in one of eight muted identity colours, showing the
 * team's initials - or its code (T04) when names are anonymised (FR19).
 */
@Component({
  selector: 'pf-team-mark',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class]': 'classes()', '[style.background]': 'background()', 'aria-hidden': 'true' },
  template: `{{ label() }}`,
})
export class TeamMark {
  readonly name = input.required<string>();
  readonly code = input<string | null | undefined>();
  readonly colorIndex = input<number | null | undefined>();
  readonly anonymised = input(false, { transform: booleanAttribute });
  readonly size = input<IdentitySize>('md');
  protected readonly label = computed(() => (this.anonymised() && this.code() ? this.code()! : initials(this.name())));
  protected readonly background = computed(() => {
    const index = this.colorIndex() ?? hashIndex(this.name());
    return `var(--team-${((index % 8) + 8) % 8})`;
  });
  protected readonly classes = computed(() =>
    cn(
      'inline-flex shrink-0 select-none items-center justify-center rounded-[10px] font-semibold tracking-tight text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.22),inset_0_-1px_0_rgba(0,0,0,0.15)]',
      SIZES[this.size()],
    ),
  );
}
