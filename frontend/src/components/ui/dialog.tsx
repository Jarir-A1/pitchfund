"use client";

import { AlertDialog, Dialog as DialogPrimitive } from "radix-ui";
import { X } from "lucide-react";
import { createContext, useCallback, useContext, useRef, useState, type FormEvent, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Button } from "./button";

/* -----------------------------------------------------------------------------
   Dialog: Radix handles focus trapping, Escape, aria-modal and focus return.
   ----------------------------------------------------------------------------- */
export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  size = "md",
  onSubmit,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  size?: "sm" | "md" | "lg" | "xl";
  /** When given, the body becomes a <form> so Enter submits. */
  onSubmit?: (e: FormEvent<HTMLFormElement>) => void;
}) {
  const width = { sm: "max-w-[420px]", md: "max-w-[540px]", lg: "max-w-[720px]", xl: "max-w-[960px]" }[size];
  const body = (
    <>
      <div className="max-h-[calc(100dvh-220px)] overflow-y-auto px-5 py-4">{children}</div>
      {footer && <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line bg-surface-2 px-5 py-3">{footer}</div>}
    </>
  );
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-[var(--scrim)]" />
        <DialogPrimitive.Content
          className={cn(
            "fixed left-1/2 top-[8vh] z-50 w-[calc(100%-24px)] -translate-x-1/2 overflow-hidden rounded-[var(--r-xl)] border border-line bg-surface shadow-pop",
            width,
          )}
        >
          <div className="flex items-start gap-3 border-b border-line px-5 py-4">
            <div className="min-w-0 flex-1">
              <DialogPrimitive.Title className="text-[16px] font-semibold">{title}</DialogPrimitive.Title>
              {description ? (
                <DialogPrimitive.Description className="mt-1 text-[13px] text-fg-muted">{description}</DialogPrimitive.Description>
              ) : (
                <DialogPrimitive.Description className="sr-only">{typeof title === "string" ? title : "Dialog"}</DialogPrimitive.Description>
              )}
            </div>
            <DialogPrimitive.Close
              className="-mr-1.5 -mt-1 inline-flex size-8 items-center justify-center rounded-[var(--r)] text-fg-subtle hover:bg-surface-3 hover:text-fg"
              aria-label="Close"
            >
              <X className="size-4" />
            </DialogPrimitive.Close>
          </div>
          {onSubmit ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                onSubmit(e);
              }}
              noValidate
            >
              {body}
            </form>
          ) : (
            body
          )}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

/* -----------------------------------------------------------------------------
   Drawer: a side panel (guided tour, filters, details on mobile).
   ----------------------------------------------------------------------------- */
export function Drawer({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  icon,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  icon?: ReactNode;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-[var(--scrim)]" />
        <DialogPrimitive.Content className="fixed inset-y-0 right-0 z-50 flex w-full max-w-[440px] flex-col border-l border-line bg-surface shadow-pop">
          <div className="flex items-start gap-3 border-b border-line px-5 py-4">
            {icon && <div className="mt-0.5">{icon}</div>}
            <div className="min-w-0 flex-1">
              <DialogPrimitive.Title className="text-[16px] font-semibold">{title}</DialogPrimitive.Title>
              <DialogPrimitive.Description className={description ? "mt-0.5 text-[13px] text-fg-muted" : "sr-only"}>
                {description ?? "Side panel"}
              </DialogPrimitive.Description>
            </div>
            <DialogPrimitive.Close className="inline-flex size-8 items-center justify-center rounded-[var(--r)] text-fg-subtle hover:bg-surface-3 hover:text-fg" aria-label="Close">
              <X className="size-4" />
            </DialogPrimitive.Close>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
          {footer && <div className="border-t border-line bg-surface-2 px-5 py-3">{footer}</div>}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

/* -----------------------------------------------------------------------------
   Confirm dialogs, opened imperatively:  const confirm = useConfirm();
   if (await confirm({ title, message, confirmLabel, tone: "danger" })) { ... }
   ----------------------------------------------------------------------------- */
export type ConfirmOptions = {
  title: ReactNode;
  message?: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: "primary" | "danger";
  /** Require typing a reason (audited actions). The reason is returned. */
  requireReason?: { label: string; placeholder?: string };
};

type ConfirmResult = { confirmed: boolean; reason?: string };
type ConfirmFn = (opts: ConfirmOptions) => Promise<ConfirmResult>;

const ConfirmContext = createContext<ConfirmFn | null>(null);

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [opts, setOpts] = useState<ConfirmOptions | null>(null);
  const [reason, setReason] = useState("");
  const resolver = useRef<((r: ConfirmResult) => void) | null>(null);

  const confirm = useCallback<ConfirmFn>((o) => {
    setOpts(o);
    setReason("");
    return new Promise<ConfirmResult>((resolve) => {
      resolver.current = resolve;
    });
  }, []);

  const close = (result: ConfirmResult) => {
    resolver.current?.(result);
    resolver.current = null;
    setOpts(null);
  };

  const reasonMissing = !!opts?.requireReason && reason.trim().length < 3;

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      <AlertDialog.Root open={!!opts} onOpenChange={(o) => !o && close({ confirmed: false })}>
        <AlertDialog.Portal>
          <AlertDialog.Overlay className="fixed inset-0 z-[60] bg-[var(--scrim)]" />
          <AlertDialog.Content className="fixed left-1/2 top-[18vh] z-[60] w-[calc(100%-24px)] max-w-[460px] -translate-x-1/2 rounded-[var(--r-xl)] border border-line bg-surface p-5 shadow-pop">
            <AlertDialog.Title className="text-[16px] font-semibold">{opts?.title}</AlertDialog.Title>
            <AlertDialog.Description asChild>
              <div className="mt-2 text-[13.5px] leading-relaxed text-fg-muted">{opts?.message}</div>
            </AlertDialog.Description>
            {opts?.requireReason && (
              <div className="mt-4 space-y-1.5">
                <label className="text-[13px] font-medium" htmlFor="confirm-reason">
                  {opts.requireReason.label}
                </label>
                <textarea
                  id="confirm-reason"
                  rows={3}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  placeholder={opts.requireReason.placeholder}
                  className="w-full rounded-[var(--r)] border border-line-strong bg-surface px-3 py-2 text-[14px] focus:border-focus focus:outline-none focus:ring-[3px] focus:ring-focus/20"
                />
                <p className="text-[12px] text-fg-subtle">Recorded in the audit log with your name and the time.</p>
              </div>
            )}
            <div className="mt-5 flex justify-end gap-2">
              <AlertDialog.Cancel asChild>
                <Button variant="secondary">{opts?.cancelLabel ?? "Cancel"}</Button>
              </AlertDialog.Cancel>
              <Button
                variant={opts?.tone === "danger" ? "danger" : "primary"}
                disabled={reasonMissing}
                onClick={() => close({ confirmed: true, reason: reason.trim() || undefined })}
              >
                {opts?.confirmLabel ?? "Confirm"}
              </Button>
            </div>
          </AlertDialog.Content>
        </AlertDialog.Portal>
      </AlertDialog.Root>
    </ConfirmContext.Provider>
  );
}

export function useConfirm(): ConfirmFn {
  const fn = useContext(ConfirmContext);
  if (!fn) throw new Error("useConfirm must be used inside <ConfirmProvider>");
  return fn;
}
