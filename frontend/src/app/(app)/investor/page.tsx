"use client";

import { MailOpen } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { Crumbs } from "@/components/shell/crumbs";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, Skeleton } from "@/components/ui/feedback";
import { PageHeader } from "@/components/ui/page";
import { useMe } from "@/lib/auth";

export default function InvestorHomePage() {
  const router = useRouter();
  const { data: me } = useMe();
  const first = me?.memberships.find((m) => m.status !== "archived") ?? me?.memberships[0];

  useEffect(() => {
    if (first) router.replace(`/investor/c/${first.campaign_id}/browse`);
  }, [first, router]);

  if (!me || first) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-48" />
      </div>
    );
  }

  return (
    <>
      <Crumbs items={[{ label: "Invitations" }]} />
      <PageHeader title={`Welcome, ${me.user.full_name.split(" ")[0]}`} description="Investors back student pitches with virtual dollars. No real money is involved." />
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
