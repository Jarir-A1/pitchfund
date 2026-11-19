"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

export type Crumb = { label: string; href?: string };

const CrumbContext = createContext<{ crumbs: Crumb[]; setCrumbs: (c: Crumb[]) => void } | null>(null);

export function CrumbsProvider({ children }: { children: ReactNode }) {
  const [crumbs, setCrumbs] = useState<Crumb[]>([]);
  return <CrumbContext.Provider value={{ crumbs, setCrumbs }}>{children}</CrumbContext.Provider>;
}

export function useCrumbState(): Crumb[] {
  return useContext(CrumbContext)?.crumbs ?? [];
}

/**
 * Pages declare their breadcrumb trail:  <Crumbs items={[{label:"Campaigns", href:"/lecturer"}, {label: title}]} />
 * The top bar renders it. The role's home is prepended automatically.
 */
export function Crumbs({ items }: { items: Crumb[] }) {
  const ctx = useContext(CrumbContext);
  const key = JSON.stringify(items);
  useEffect(() => {
    ctx?.setCrumbs(items);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => () => ctx?.setCrumbs([]), []); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}
