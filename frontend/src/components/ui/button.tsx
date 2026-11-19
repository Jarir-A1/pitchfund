"use client";

import { Slot } from "radix-ui";
import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Spinner } from "./feedback";

type Variant = "primary" | "secondary" | "ghost" | "danger" | "subtle" | "link";
type Size = "sm" | "md" | "lg";

const base =
  "inline-flex items-center justify-center gap-2 whitespace-nowrap font-medium select-none " +
  "transition-[background-color,border-color,color,box-shadow] duration-150 " +
  "disabled:pointer-events-none disabled:opacity-50 [&_svg]:shrink-0";

const variants: Record<Variant, string> = {
  primary:
    "bg-primary text-on-fill border border-primary hover:bg-primary-hover hover:border-primary-hover active:bg-primary-press shadow-1",
  secondary:
    "bg-surface text-fg border border-line-strong hover:bg-surface-3 active:bg-sunken shadow-1",
  ghost: "bg-transparent text-fg-muted border border-transparent hover:bg-surface-3 hover:text-fg",
  danger: "bg-danger text-on-fill border border-danger hover:brightness-95 active:brightness-90 shadow-1",
  subtle: "bg-primary-soft text-link border border-primary-line hover:brightness-[0.98]",
  link: "bg-transparent text-link border-0 px-0 h-auto hover:underline underline-offset-2",
};

const sizes: Record<Size, string> = {
  sm: "h-8 px-2.5 text-[13px] rounded-[var(--r)] [&_svg]:size-3.5",
  md: "h-9 px-3.5 text-[14px] rounded-[var(--r)] [&_svg]:size-4",
  lg: "h-11 px-5 text-[15px] rounded-[var(--r-lg)] [&_svg]:size-[18px]",
};

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant;
  size?: Size;
  loading?: boolean;
  block?: boolean;
  asChild?: boolean;
  icon?: ReactNode;
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "primary", size = "md", loading, block, asChild, icon, className, children, disabled, type, ...props },
  ref,
) {
  const Comp = asChild ? Slot.Root : "button";
  return (
    <Comp
      ref={ref}
      type={asChild ? undefined : (type ?? "button")}
      className={cn(base, variants[variant], variant !== "link" && sizes[size], block && "w-full", className)}
      disabled={asChild ? undefined : disabled || loading}
      aria-busy={loading || undefined}
      {...props}
    >
      {asChild ? (
        children
      ) : (
        <>
          {loading ? <Spinner size={size === "lg" ? 18 : 14} /> : icon}
          {children}
        </>
      )}
    </Comp>
  );
});

export const IconButton = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & { label: string; size?: "sm" | "md"; bordered?: boolean }
>(function IconButton({ label, size = "md", bordered, className, children, type, ...props }, ref) {
  return (
    <button
      ref={ref}
      type={type ?? "button"}
      aria-label={label}
      title={label}
      className={cn(
        "inline-flex items-center justify-center rounded-[var(--r)] text-fg-muted transition-colors duration-150",
        "hover:bg-surface-3 hover:text-fg disabled:opacity-50 disabled:pointer-events-none",
        size === "sm" ? "size-8 [&_svg]:size-4" : "size-9 [&_svg]:size-[18px]",
        bordered && "border border-line bg-surface",
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
});
