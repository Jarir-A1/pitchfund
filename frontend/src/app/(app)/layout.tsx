"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";
import { AppShell } from "@/components/shell/app-shell";
import { Skeleton } from "@/components/ui/feedback";
import { homeFor, useMe } from "@/lib/auth";

/** Areas each role may open. Everyone may open /profile. */
const AREA_ROLE: Record<string, string> = { admin: "admin", lecturer: "lecturer", student: "student", investor: "investor" };

/**
 * Signed-in area. Sends anonymous visitors to /login (remembering where they were going)
 * and keeps each role inside its own area. The server enforces every permission anyway;
 * this only avoids showing pages that would fail.
 */
export default function AppLayout({ children }: { children: ReactNode }) {
  const { data: me, isLoading } = useMe();
  const router = useRouter();
  const pathname = usePathname();
  const area = pathname.split("/")[1] ?? "";
  const wrongArea = !!me && AREA_ROLE[area] !== undefined && AREA_ROLE[area] !== me.user.role;

  useEffect(() => {
    if (isLoading) return;
    if (me === null) router.replace(`/login?next=${encodeURIComponent(pathname)}`);
    else if (wrongArea) router.replace(homeFor(me));
  }, [isLoading, me, wrongArea, pathname, router]);

  if (isLoading || !me || wrongArea) {
    return (
      <div className="min-h-dvh lg:grid lg:grid-cols-[var(--sidebar-w)_1fr]" aria-busy="true">
        <div className="hidden border-r border-line bg-surface-2 lg:block" />
        <div className="p-8">
          <Skeleton className="mb-3 h-6 w-48" />
          <Skeleton className="mb-8 h-4 w-96 max-w-full" />
          <div className="grid gap-4 sm:grid-cols-3">
            <Skeleton className="h-24" />
            <Skeleton className="h-24" />
            <Skeleton className="h-24" />
          </div>
        </div>
      </div>
    );
  }

  return <AppShell me={me}>{children}</AppShell>;
}
