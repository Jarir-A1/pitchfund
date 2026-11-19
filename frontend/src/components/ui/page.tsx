import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

/** Top of every page: badges, one real <h1>, a sentence of context, primary actions. */
export function PageHeader({
  eyebrow,
  title,
  description,
  actions,
  className,
}: {
  eyebrow?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <header className={cn("mb-6 flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between", className)}>
      <div className="min-w-0">
        {eyebrow && <div className="mb-2 flex flex-wrap items-center gap-1.5">{eyebrow}</div>}
        <h1 className="text-[22px] font-semibold tracking-tight sm:text-[24px]">{title}</h1>
        {description && <p className="mt-1.5 max-w-[72ch] text-[14px] leading-relaxed text-fg-muted">{description}</p>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

export function SectionHeader({ title, description, actions, className }: { title: ReactNode; description?: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <div className={cn("mb-3 flex items-end justify-between gap-3", className)}>
      <div>
        <h2 className="text-[15px] font-semibold">{title}</h2>
        {description && <p className="mt-0.5 text-[13px] text-fg-muted">{description}</p>}
      </div>
      {actions}
    </div>
  );
}

/** Two-column layout used by detail pages: main column + a narrower aside. */
export function Split({ main, aside, className, reverseOnMobile }: { main: ReactNode; aside: ReactNode; className?: string; reverseOnMobile?: boolean }) {
  return (
    <div className={cn("grid grid-cols-1 gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(300px,380px)]", className)}>
      <div className={cn("min-w-0 space-y-5", reverseOnMobile && "order-2 lg:order-none")}>{main}</div>
      <div className="min-w-0 space-y-5">{aside}</div>
    </div>
  );
}
