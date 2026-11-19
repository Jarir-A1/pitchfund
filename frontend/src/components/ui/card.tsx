import type { HTMLAttributes, ReactNode } from "react";
import { cn } from "@/lib/utils";

export function Card({ className, children, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={cn("rounded-[var(--r-lg)] border border-line bg-surface shadow-1", className)} {...props}>
      {children}
    </div>
  );
}

export function CardHeader({
  title,
  description,
  actions,
  icon,
  className,
  as: Heading = "h2",
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  icon?: ReactNode;
  className?: string;
  as?: "h2" | "h3";
}) {
  return (
    <div className={cn("flex items-start gap-3 border-b border-line px-4 py-3.5 sm:px-5", className)}>
      {icon && <div className="mt-0.5 shrink-0">{icon}</div>}
      <div className="min-w-0 flex-1">
        <Heading className="text-[15px] font-semibold leading-tight">{title}</Heading>
        {description && <p className="mt-0.5 text-[13px] text-fg-muted">{description}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

export function CardBody({ className, children, ...props }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={cn("px-4 py-4 sm:px-5", className)} {...props}>
      {children}
    </div>
  );
}

export function CardFooter({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div className={cn("flex flex-wrap items-center gap-3 border-t border-line bg-surface-2 px-4 py-3 sm:px-5 rounded-b-[var(--r-lg)]", className)}>
      {children}
    </div>
  );
}

/** Small square icon tile used in card headers ("AI Judge", "Wallet", ...). */
export function IconTile({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "primary" | "ai" | "funding" | "award" | "warning" | "danger" }) {
  const toneClass = {
    neutral: "bg-surface-3 text-fg-muted",
    primary: "bg-primary-soft text-link",
    ai: "bg-ai-soft text-ai",
    funding: "bg-funding-soft text-funding",
    award: "bg-award-soft text-award",
    warning: "bg-warning-soft text-warning",
    danger: "bg-danger-soft text-danger",
  }[tone];
  return <span className={cn("inline-flex size-8 items-center justify-center rounded-[var(--r)] [&_svg]:size-4", toneClass)}>{children}</span>;
}
