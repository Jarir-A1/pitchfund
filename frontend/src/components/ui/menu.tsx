"use client";

import { DropdownMenu, Tabs as TabsPrimitive, Tooltip as TooltipPrimitive } from "radix-ui";
import { Check } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/* ----------------------------------------------------------------------------- Menu */
export const Menu = DropdownMenu.Root;
export const MenuTrigger = DropdownMenu.Trigger;

export function MenuContent({ children, align = "end", className }: { children: ReactNode; align?: "start" | "end" | "center"; className?: string }) {
  return (
    <DropdownMenu.Portal>
      <DropdownMenu.Content
        align={align}
        sideOffset={6}
        className={cn("z-50 min-w-[220px] rounded-[var(--r-lg)] border border-line bg-surface p-1 shadow-pop", className)}
      >
        {children}
      </DropdownMenu.Content>
    </DropdownMenu.Portal>
  );
}

export function MenuItem({
  children,
  icon,
  onSelect,
  danger,
  checked,
  disabled,
}: {
  children: ReactNode;
  icon?: ReactNode;
  onSelect?: () => void;
  danger?: boolean;
  checked?: boolean;
  disabled?: boolean;
}) {
  return (
    <DropdownMenu.Item
      disabled={disabled}
      onSelect={onSelect}
      className={cn(
        "flex h-8 cursor-pointer select-none items-center gap-2.5 rounded-[var(--r)] px-2 text-[13.5px] outline-none",
        "data-[highlighted]:bg-surface-3 data-[disabled]:pointer-events-none data-[disabled]:opacity-50 [&_svg]:size-4",
        danger ? "text-danger" : "text-fg",
      )}
    >
      <span className={cn("inline-flex w-4 justify-center", danger ? "text-danger" : "text-fg-subtle")}>{icon}</span>
      <span className="flex-1 truncate">{children}</span>
      {checked && <Check className="size-4 text-link" aria-label="current" />}
    </DropdownMenu.Item>
  );
}

export function MenuLabel({ children }: { children: ReactNode }) {
  return <DropdownMenu.Label className="px-2 pb-1 pt-2 text-[11.5px] font-medium uppercase tracking-[0.05em] text-fg-subtle">{children}</DropdownMenu.Label>;
}

export function MenuSeparator() {
  return <DropdownMenu.Separator className="my-1 h-px bg-line" />;
}

/* ----------------------------------------------------------------------------- Tabs */
export function Tabs({
  value,
  onValueChange,
  items,
  className,
  children,
}: {
  value: string;
  onValueChange: (value: string) => void;
  items: { value: string; label: ReactNode; count?: number; disabled?: boolean }[];
  className?: string;
  children?: ReactNode;
}) {
  return (
    <TabsPrimitive.Root value={value} onValueChange={onValueChange} className={className}>
      <TabsPrimitive.List className="-mx-1 flex gap-1 overflow-x-auto border-b border-line px-1" aria-label="Sections">
        {items.map((item) => (
          <TabsPrimitive.Trigger
            key={item.value}
            value={item.value}
            disabled={item.disabled}
            className={cn(
              "relative -mb-px inline-flex h-10 shrink-0 items-center gap-2 border-b-2 border-transparent px-2.5 text-[13.5px] font-medium text-fg-muted",
              "hover:text-fg data-[state=active]:border-primary data-[state=active]:text-fg disabled:opacity-40",
            )}
          >
            {item.label}
            {item.count !== undefined && (
              <span className="num rounded-[3px] bg-surface-3 px-1.5 py-px text-[11.5px] text-fg-muted">{item.count}</span>
            )}
          </TabsPrimitive.Trigger>
        ))}
      </TabsPrimitive.List>
      {children}
    </TabsPrimitive.Root>
  );
}

export const TabPanel = ({ value, children, className }: { value: string; children: ReactNode; className?: string }) => (
  <TabsPrimitive.Content value={value} className={cn("pt-5 focus-visible:outline-none", className)}>
    {children}
  </TabsPrimitive.Content>
);

/* ----------------------------------------------------------------------------- Tooltip */
export function TooltipProvider({ children }: { children: ReactNode }) {
  return <TooltipPrimitive.Provider delayDuration={250}>{children}</TooltipPrimitive.Provider>;
}

export function Tooltip({ content, children, side = "top" }: { content: ReactNode; children: ReactNode; side?: "top" | "bottom" | "left" | "right" }) {
  return (
    <TooltipPrimitive.Root>
      <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content
          side={side}
          sideOffset={6}
          className="z-50 max-w-[280px] rounded-[var(--r)] bg-fg px-2.5 py-1.5 text-[12.5px] leading-snug text-bg shadow-pop"
        >
          {content}
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  );
}
