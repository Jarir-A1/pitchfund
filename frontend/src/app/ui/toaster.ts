import { DOCUMENT } from '@angular/common';
import { ApplicationRef, ChangeDetectionStrategy, Component, DestroyRef, EnvironmentInjector, createComponent, inject } from '@angular/core';
import { LucideCircleAlert, LucideCircleCheck, LucideInfo, LucideX } from '@lucide/angular';
import { ToastService } from '../core/toast';

/**
 * Renders the notices from ToastService in the bottom-right corner.
 *
 * Mount it with `mountToaster()` so it lives directly under <body>: the CDK hides every other
 * body child from screen readers (aria-hidden) while a dialog is open, but skips elements that
 * carry aria-live, and it needs to sit outside <pf-root> to be visible above the overlay layer.
 */
@Component({
  selector: 'pf-toaster',
  imports: [LucideCircleCheck, LucideCircleAlert, LucideInfo, LucideX],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class: 'no-print pointer-events-none fixed bottom-4 right-4 z-[70] flex w-[calc(100%-32px)] max-w-[360px] flex-col gap-2',
    'aria-live': 'polite',
    '(mouseenter)': 'toasts.pause()',
    '(mouseleave)': 'toasts.resume()',
  },
  template: `
    @for (t of toasts.items(); track t.id) {
      <div
        class="pointer-events-auto flex items-start gap-2.5 rounded-[var(--r-lg)] border border-line bg-surface px-3.5 py-3 text-[13.5px] text-fg shadow-pop"
        [attr.role]="t.kind === 'error' ? 'alert' : 'status'"
      >
        @switch (t.kind) {
          @case ('success') {
            <svg lucideCircleCheck class="mt-[1px] size-4 shrink-0 text-success" aria-hidden="true"></svg>
          }
          @case ('error') {
            <svg lucideCircleAlert class="mt-[1px] size-4 shrink-0 text-danger" aria-hidden="true"></svg>
          }
          @case ('info') {
            <svg lucideInfo class="mt-[1px] size-4 shrink-0 text-info" aria-hidden="true"></svg>
          }
        }
        <div class="min-w-0 flex-1">
          <div class="font-medium leading-snug">{{ t.title }}</div>
          @if (t.description) {
            <div class="mt-0.5 break-words text-[12.5px] text-fg-muted">{{ t.description }}</div>
          }
        </div>
        @if (t.action) {
          <button
            type="button"
            class="shrink-0 self-center rounded-[var(--r)] bg-primary px-2 py-1 text-[12.5px] font-medium text-on-fill hover:bg-primary-hover"
            (click)="t.action.onClick(); toasts.dismiss(t.id)"
          >
            {{ t.action.label }}
          </button>
        }
        <button
          type="button"
          class="-mr-1 -mt-0.5 inline-flex size-6 shrink-0 items-center justify-center rounded-[var(--r-sm)] text-fg-subtle hover:bg-surface-3 hover:text-fg"
          aria-label="Close notification"
          (click)="toasts.dismiss(t.id)"
        >
          <svg lucideX class="size-3.5"></svg>
        </button>
      </div>
    }
  `,
})
export class Toaster {
  protected readonly toasts = inject(ToastService);
}

/**
 * Creates <pf-toaster> as a direct child of <body>, above the CDK overlay container (z-60), so
 * a notice stays visible and is still announced while a dialog is open. The `aria-live`
 * attribute is set up front (not only by the host binding) so the CDK sees it the first time a
 * dialog opens.
 */
export function mountToaster(): void {
  const doc = inject(DOCUMENT);
  const appRef = inject(ApplicationRef);
  const injector = inject(EnvironmentInjector);
  const destroyRef = inject(DestroyRef);

  const host = doc.createElement('pf-toaster');
  host.setAttribute('aria-live', 'polite');
  doc.body.appendChild(host);
  const ref = createComponent(Toaster, { environmentInjector: injector, hostElement: host });
  appRef.attachView(ref.hostView);
  destroyRef.onDestroy(() => {
    appRef.detachView(ref.hostView);
    ref.destroy();
    host.remove();
  });
}
