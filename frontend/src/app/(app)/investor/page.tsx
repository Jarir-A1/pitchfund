"use client";

import { ChevronRight, MailOpen, Search } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect } from "react";
import { Crumbs } from "@/components/shell/crumbs";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, IconTile } from "@/components/ui/card";
import { EmptyState, Skeleton } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { useMe } from "@/lib/auth";

function PageSkeleton() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-8 w-48" />
      <Skeleton className="h-48" />
    </div>
  );
}

export default function InvestorHomePage() {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <InvestorHome />
    </Suspense>
  );
}

/**
 * /investor: the campaign picker. With exactly one campaign that is not archived it opens
 * that campaign directly, unless the URL asks for the picker (?pick=1).
 */
function InvestorHome() {
  const router = useRouter();
  const params = useSearchParams();
  const { data: me } = useMe();
  const picking = params.get("pick") === "1";

  const live = me?.memberships.filter((m) => m.status !== "archived") ?? [];
  const target = live.length === 1 && !picking ? live[0].campaign_id : null;
  useEffect(() => {
    if (target) router.replace(`/investor/c/${target}/browse`);
  }, [target, router]);

  if (!me || target) return <PageSkeleton />;

  const firstName = me.user.full_name.split(" ")[0];

  if (me.memberships.length === 0) {
    return (
      <>
        <Crumbs items={[{ label: "Invitations" }]} />
        <PageHeader title={`Welcome, ${firstName}`} description="Investors back student pitches with virtual dollars. No real money is involved." />
        <Card>
          <EmptyState
            icon={MailOpen}
            title="No campaign invitation yet"
            action={
              <Button asChild variant="secondary">
                <Link href="/profile">Open your profile</Link>
              </Button>
            }
          >
            A lecturer invites you to each campaign by email. When you accept, the campaign appears here and you can browse pitches and
            place your investments. Ask the lecturer to send a new invitation if you cannot find yours.
          </EmptyState>
        </Card>
      </>
    );
  }

  // Live campaigns first, archived ones after.
  const memberships = [...me.memberships].sort((a, b) => Number(a.status === "archived") - Number(b.status === "archived"));

  return (
    <>
      <Crumbs items={[{ label: "My campaigns" }]} />
      <PageHeader title={`Welcome, ${firstName}`} description="Choose a campaign to browse its pitches. You invest virtual dollars. No real money is involved." />
      <Card className="max-w-[720px]">
        <CardHeader icon={<IconTile tone="funding"><Search /></IconTile>} title="My campaigns" description="Each campaign you were invited to." />
        <ul className="divide-y divide-line">
          {memberships.map((m) => (
            <li key={m.campaign_id}>
              <Link
                href={`/investor/c/${m.campaign_id}/browse`}
                className="group flex items-center gap-3 px-4 py-3 no-underline hover:bg-surface-2 hover:no-underline sm:px-5"
              >
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[14px] font-semibold text-fg">{m.title}</span>
                  {m.owner_name && <span className="block truncate text-[12.5px] text-fg-muted">Lecturer: {m.owner_name}</span>}
                </span>
                <StatusBadge status={m.status} />
                <ChevronRight className="size-4 shrink-0 text-fg-subtle group-hover:text-fg-muted" aria-hidden />
              </Link>
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}
