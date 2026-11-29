import { ChangeDetectionStrategy, Component, inject, input, signal } from '@angular/core';
import { LucideCheck, LucideCopy } from '@lucide/angular';
import { ClipboardService } from '../../core/clipboard';
import { Button } from '../../ui/button';
import { Notice } from '../../ui/feedback';

/**
 * Shown when the server has no email service yet (EMAIL_BACKEND=console, outside production)
 * and returns the link directly instead of emailing it.
 */
@Component({
  selector: 'pf-dev-link',
  imports: [Notice, Button, LucideCheck, LucideCopy],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'block' },
  template: `
    <pf-notice tone="info" title="Email is not set up on this server yet, so here is the link:">
      <div class="mt-2 flex items-center gap-2">
        <input
          readonly
          [value]="link()"
          aria-label="Link"
          (focus)="$any($event.target).select()"
          class="h-8 min-w-0 flex-1 rounded-[var(--r)] border border-line-strong bg-surface px-2 font-mono text-[12px] text-fg"
        />
        <button pfButton size="sm" variant="secondary" (click)="copy()">
          @if (copied()) {
            <svg lucideCheck></svg>
          } @else {
            <svg lucideCopy></svg>
          }
          {{ copied() ? 'Copied' : 'Copy' }}
        </button>
      </div>
      <a [href]="link()" class="mt-2 inline-block text-[12.5px]">Open the link</a>
    </pf-notice>
  `,
})
export class DevLink {
  private readonly clipboard = inject(ClipboardService);
  readonly link = input.required<string>();
  protected readonly copied = signal(false);

  protected async copy(): Promise<void> {
    if (await this.clipboard.copy(this.link())) {
      this.copied.set(true);
      setTimeout(() => this.copied.set(false), 2000);
    }
  }
}
