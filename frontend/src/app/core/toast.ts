import { Injectable, signal } from '@angular/core';

export type ToastKind = 'success' | 'error' | 'info' | 'message';
export type ToastOptions = {
  description?: string;
  duration?: number;
  action?: { label: string; onClick: () => void };
};
export type ToastItem = ToastOptions & { id: number; kind: ToastKind; title: string };

/**
 * Small pop-up notices in the bottom-right corner (the React version used "sonner").
 * Rendered by <pf-toaster>, mounted under <body> by mountToaster() (see ui/toaster.ts).
 */
@Injectable({ providedIn: 'root' })
export class ToastService {
  readonly items = signal<ToastItem[]>([]);
  private nextId = 1;
  private readonly timers = new Map<number, ReturnType<typeof setTimeout>>();

  success(title: string, opts: ToastOptions = {}): void {
    this.show('success', title, opts);
  }
  error(title: string, opts: ToastOptions = {}): void {
    this.show('error', title, { duration: 6000, ...opts });
  }
  info(title: string, opts: ToastOptions = {}): void {
    this.show('info', title, opts);
  }
  message(title: string, opts: ToastOptions = {}): void {
    this.show('message', title, opts);
  }

  dismiss(id: number): void {
    clearTimeout(this.timers.get(id));
    this.timers.delete(id);
    this.items.update((list) => list.filter((t) => t.id !== id));
  }

  /** Pause auto-close while the pointer is over the toasts, like most toast libraries do. */
  pause(): void {
    for (const timer of this.timers.values()) clearTimeout(timer);
    this.timers.clear();
  }
  resume(): void {
    for (const item of this.items()) this.schedule(item);
  }

  private show(kind: ToastKind, title: string, opts: ToastOptions): void {
    const item: ToastItem = { id: this.nextId++, kind, title, ...opts };
    // Keep the newest few; older ones leave first.
    this.items.update((list) => [...list.slice(-3), item]);
    this.schedule(item);
  }

  private schedule(item: ToastItem): void {
    clearTimeout(this.timers.get(item.id));
    this.timers.set(
      item.id,
      setTimeout(() => this.dismiss(item.id), item.duration ?? 4000),
    );
  }
}
