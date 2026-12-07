import { Dialog as CdkDialog, DialogRef, DIALOG_DATA } from '@angular/cdk/dialog';
import { Overlay } from '@angular/cdk/overlay';
import {
  ChangeDetectionStrategy,
  Component,
  Injectable,
  OnDestroy,
  TemplateRef,
  booleanAttribute,
  computed,
  effect,
  inject,
  input,
  model,
  output,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { LucideX } from '@lucide/angular';
import { Button } from './button';
import { uid } from './field';

const WIDTHS = { sm: '420px', md: '540px', lg: '720px', xl: '960px' };

/**
 * A modal dialog. The Angular CDK handles focus trapping, Escape, aria-modal and
 * returning focus to the button that opened it.
 *
 *   <pf-dialog [(open)]="inviteOpen" title="Invite" [form]="true" (submitted)="save()">
 *     …fields…
 *     <ng-container footer><button pfButton type="submit">Send</button></ng-container>
 *   </pf-dialog>
 *
 * With `form`, the body becomes a <form> so Enter submits.
 */
@Component({
  selector: 'pf-dialog',
  imports: [LucideX, NgTemplateOutlet],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'hidden' },
  template: `
    <ng-template #tpl>
      <!-- A glass panel over the dimmed, blurred page. The body stays near solid for reading. -->
      <div class="glass-strong pf-pop-in overflow-hidden rounded-[22px]">
        <div class="flex items-start gap-3 border-b border-[var(--glass-divider)] px-5 py-4">
          <div class="min-w-0 flex-1">
            <h2 [id]="titleId" class="text-[16px] font-semibold">{{ title() }}</h2>
            @if (description()) {
              <p [id]="descId" class="mt-1 text-[13px] text-fg-muted">{{ description() }}</p>
            }
            <div class="mt-1 text-[13px] text-fg-muted empty:hidden"><ng-content select="[description]" /></div>
          </div>
          @if (closable()) {
            <button
              type="button"
              [disabled]="!dismissible()"
              (click)="open.set(false)"
              class="pf-press -mr-1.5 -mt-1 inline-flex size-8 items-center justify-center rounded-full text-fg-subtle hover:bg-[var(--glass-hover)] hover:text-fg"
              aria-label="Close"
            >
              <svg lucideX class="size-4"></svg>
            </button>
          }
        </div>
        @if (form()) {
          <form novalidate (submit)="$event.preventDefault(); submitted.emit()">
            <ng-container *ngTemplateOutlet="body" />
          </form>
        } @else {
          <ng-container *ngTemplateOutlet="body" />
        }
      </div>
      <ng-template #body>
        <div class="max-h-[calc(100dvh-220px)] overflow-y-auto bg-[var(--card)] px-5 py-4"><ng-content /></div>
        <div class="flex flex-wrap items-center justify-end gap-2 border-t border-[var(--glass-divider)] px-5 py-3 empty:hidden"><ng-content select="[footer]" /></div>
      </ng-template>
    </ng-template>
  `,
})
export class Dialog implements OnDestroy {
  private readonly cdk = inject(CdkDialog);
  private readonly overlay = inject(Overlay);
  private readonly tpl = viewChild.required<TemplateRef<unknown>>('tpl');
  private ref: DialogRef<unknown> | null = null;

  readonly open = model(false);
  readonly title = input.required<string>();
  readonly description = input<string | null | undefined>();
  readonly size = input<keyof typeof WIDTHS>('md');
  readonly form = input(false, { transform: booleanAttribute });
  /** False for a required step: Escape and the backdrop do not close it, and there is no close button. */
  readonly closable = input(true, { transform: booleanAttribute });
  /**
   * Live switch for "do not close right now" (bind it to `!mutation.isPending()`). The CDK reads
   * `disableClose` from its config only once, so it is pushed onto the open dialog ref by an
   * effect. Escape and backdrop clicks then cannot close a dialog while it is saving.
   */
  readonly dismissible = input(true, { transform: booleanAttribute });
  readonly submitted = output<void>();
  protected readonly titleId = uid('dlg-title');
  protected readonly descId = uid('dlg-desc');

  constructor() {
    effect(() => {
      const isOpen = this.open();
      untracked(() => (isOpen ? this.show() : this.hide()));
    });
    // Keep the CDK's own flag in step with the inputs after the dialog is already open.
    effect(() => {
      const locked = !this.closable() || !this.dismissible();
      if (this.ref) this.ref.disableClose = locked;
    });
  }

  private show(): void {
    if (this.ref) return;
    this.ref = this.cdk.open(this.tpl(), {
      width: 'calc(100% - 24px)',
      maxWidth: WIDTHS[this.size()],
      positionStrategy: this.overlay.position().global().centerHorizontally().top('8vh'),
      backdropClass: 'pf-backdrop',
      panelClass: 'pf-dialog-panel',
      ariaLabelledBy: this.titleId,
      ariaDescribedBy: this.description() ? this.descId : null,
      disableClose: !this.closable() || !this.dismissible(),
      autoFocus: 'first-tabbable',
      restoreFocus: true,
    });
    const ref = this.ref;
    // Whatever closed the dialog (Escape, backdrop, the parent), tell the parent: otherwise its
    // "open" flag stays true and the button that opens the dialog does nothing any more.
    ref.closed.subscribe(() => {
      if (this.ref === ref) this.ref = null;
      this.open.set(false);
    });
  }

  private hide(): void {
    const ref = this.ref;
    this.ref = null;
    ref?.close();
  }

  ngOnDestroy(): void {
    this.hide();
  }
}

/** A side panel (guided tour). Optional `icon` and `footer` slots. */
@Component({
  selector: 'pf-drawer',
  imports: [LucideX],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'hidden' },
  template: `
    <ng-template #tpl>
      <div class="glass-strong pf-drawer-in m-2 flex h-[calc(100dvh-16px)] w-[calc(100%-16px)] flex-col overflow-hidden rounded-[22px]">
        <div class="flex items-start gap-3 border-b border-[var(--glass-divider)] px-5 py-4">
          <div class="mt-0.5 empty:hidden"><ng-content select="[icon]" /></div>
          <div class="min-w-0 flex-1">
            <h2 [id]="titleId" class="text-[16px] font-semibold">{{ title() }}</h2>
            @if (description()) {
              <p class="mt-0.5 text-[13px] text-fg-muted">{{ description() }}</p>
            }
          </div>
          <button
            type="button"
            (click)="open.set(false)"
            class="pf-press inline-flex size-8 items-center justify-center rounded-full text-fg-subtle hover:bg-[var(--glass-hover)] hover:text-fg"
            aria-label="Close"
          >
            <svg lucideX class="size-4"></svg>
          </button>
        </div>
        <div class="min-h-0 flex-1 overflow-y-auto bg-[var(--card)] px-5 py-4"><ng-content /></div>
        <div class="border-t border-[var(--glass-divider)] px-5 py-3 empty:hidden"><ng-content select="[footer]" /></div>
      </div>
    </ng-template>
  `,
})
export class Drawer implements OnDestroy {
  private readonly cdk = inject(CdkDialog);
  private readonly overlay = inject(Overlay);
  private readonly tpl = viewChild.required<TemplateRef<unknown>>('tpl');
  private ref: DialogRef<unknown> | null = null;

  readonly open = model(false);
  readonly title = input.required<string>();
  readonly description = input<string | null | undefined>();
  protected readonly titleId = uid('drawer-title');

  constructor() {
    effect(() => {
      const isOpen = this.open();
      untracked(() => (isOpen ? this.show() : this.hide()));
    });
  }

  private show(): void {
    if (this.ref) return;
    this.ref = this.cdk.open(this.tpl(), {
      width: '100%',
      maxWidth: '440px',
      height: '100dvh',
      positionStrategy: this.overlay.position().global().right('0').top('0'),
      backdropClass: 'pf-backdrop',
      ariaLabelledBy: this.titleId,
      autoFocus: 'first-tabbable',
      restoreFocus: true,
    });
    const ref = this.ref;
    ref.closed.subscribe(() => {
      if (this.ref === ref) this.ref = null;
      this.open.set(false);
    });
  }

  private hide(): void {
    const ref = this.ref;
    this.ref = null;
    ref?.close();
  }

  ngOnDestroy(): void {
    this.hide();
  }
}

/* -----------------------------------------------------------------------------
   Confirm dialogs, opened from code:
     const { confirmed, reason } = await this.confirm.ask({ title, message, tone: 'danger' });
   ----------------------------------------------------------------------------- */
export type ConfirmOptions = {
  title: string;
  /** One string, or several paragraphs. */
  message?: string | string[];
  /** Bullet points shown under the message. */
  points?: string[];
  /** Rich content when text is not enough. */
  template?: TemplateRef<unknown>;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: 'primary' | 'danger';
  /** Require typing a reason (audited actions). The reason is returned. */
  requireReason?: { label: string; placeholder?: string };
  /** Require typing an exact text (a campaign title) before an irreversible action. */
  requireMatch?: { label: string; expected: string };
};

/** What the service passes to the dialog: the options plus the ids the CDK container refers to. */
type ConfirmData = ConfirmOptions & { titleId: string; descId: string };

export type ConfirmResult = { confirmed: boolean; reason?: string; typed?: string };

@Component({
  selector: 'pf-confirm-dialog',
  imports: [Button, NgTemplateOutlet],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'glass-strong pf-pop-in block rounded-[22px] p-5' },
  template: `
    <h2 [id]="titleId" class="text-[16px] font-semibold">{{ opts.title }}</h2>
    <div [id]="descId" class="mt-2 space-y-2 text-[13.5px] leading-relaxed text-fg-muted">
      @for (p of paragraphs; track $index) {
        <p>{{ p }}</p>
      }
      @if (opts.points?.length) {
        <ul class="list-disc space-y-1 pl-5">
          @for (p of opts.points; track $index) {
            <li>{{ p }}</li>
          }
        </ul>
      }
      @if (opts.template) {
        <ng-container *ngTemplateOutlet="opts.template" />
      }
    </div>
    @if (opts.requireReason) {
      <div class="mt-4 space-y-1.5">
        <label class="text-[13px] font-medium" [attr.for]="reasonId">{{ opts.requireReason.label }}</label>
        <textarea
          [id]="reasonId"
          rows="3"
          [value]="reason()"
          (input)="reason.set($any($event.target).value)"
          [attr.placeholder]="opts.requireReason.placeholder"
          class="w-full rounded-[10px] border border-line-strong bg-surface px-3 py-2 text-[14px] focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20"
        ></textarea>
        <p class="text-[12px] text-fg-subtle">Recorded in the audit log with your name and the time.</p>
      </div>
    }
    @if (opts.requireMatch) {
      <div class="mt-4 space-y-1.5">
        <label class="text-[13px] font-medium" [attr.for]="matchId">{{ opts.requireMatch.label }}</label>
        <p class="select-all rounded-[8px] bg-surface-2 px-2.5 py-1.5 font-mono text-[12.5px] text-fg">{{ opts.requireMatch.expected }}</p>
        <input
          [id]="matchId"
          type="text"
          autocomplete="off"
          spellcheck="false"
          [value]="typed()"
          (input)="typed.set($any($event.target).value)"
          class="h-10 w-full rounded-[10px] border border-line-strong bg-surface px-3 text-[14px] focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20"
        />
      </div>
    }
    <div class="mt-5 flex justify-end gap-2">
      <button pfButton variant="secondary" (click)="ref.close({ confirmed: false })">{{ opts.cancelLabel ?? 'Cancel' }}</button>
      <button pfButton [variant]="opts.tone === 'danger' ? 'danger' : 'primary'" [disabled]="reasonMissing() || matchMissing()" (click)="confirm()">
        {{ opts.confirmLabel ?? 'Confirm' }}
      </button>
    </div>
  `,
})
export class ConfirmDialog {
  protected readonly opts = inject<ConfirmData>(DIALOG_DATA);
  protected readonly ref = inject<DialogRef<ConfirmResult>>(DialogRef);
  protected readonly titleId = this.opts.titleId;
  protected readonly descId = this.opts.descId;
  protected readonly reasonId = uid('confirm-reason');
  protected readonly reason = signal('');
  protected readonly paragraphs = this.opts.message === undefined ? [] : Array.isArray(this.opts.message) ? this.opts.message : [this.opts.message];
  protected readonly reasonMissing = computed(() => !!this.opts.requireReason && this.reason().trim().length < 3);
  protected readonly matchId = uid('confirm-match');
  protected readonly typed = signal('');
  protected readonly matchMissing = computed(() => !!this.opts.requireMatch && this.typed().trim() !== this.opts.requireMatch.expected.trim());

  protected confirm(): void {
    this.ref.close({ confirmed: true, reason: this.reason().trim() || undefined, typed: this.typed().trim() || undefined });
  }
}

@Injectable({ providedIn: 'root' })
export class ConfirmService {
  private readonly cdk = inject(CdkDialog);
  private readonly overlay = inject(Overlay);

  ask(opts: ConfirmOptions): Promise<ConfirmResult> {
    const titleId = uid('confirm-title');
    const descId = uid('confirm-desc');
    const ref = this.cdk.open<ConfirmResult, ConfirmData, ConfirmDialog>(ConfirmDialog, {
      data: { ...opts, titleId, descId } satisfies ConfirmData,
      width: 'calc(100% - 24px)',
      maxWidth: '460px',
      positionStrategy: this.overlay.position().global().centerHorizontally().top('18vh'),
      backdropClass: 'pf-backdrop',
      // The CDK container carries the one role="alertdialog" and the name from the title/message.
      role: 'alertdialog',
      ariaLabelledBy: titleId,
      ariaDescribedBy: descId,
      autoFocus: 'first-tabbable',
      restoreFocus: true,
    });
    return new Promise((resolve) => ref.closed.subscribe((r) => resolve(r ?? { confirmed: false })));
  }
}

export const DIALOG = [Dialog, Drawer] as const;
