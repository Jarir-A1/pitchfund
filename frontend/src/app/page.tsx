"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { Spinner } from "@/components/ui/feedback";
import { homeFor, useMe } from "@/lib/auth";

/** "/" sends people to their own home page, or to sign in. */
export default function IndexPage() {
  const { data: me, isLoading } = useMe();
  const router = useRouter();
  useEffect(() => {
    if (!isLoading) router.replace(homeFor(me));
  }, [isLoading, me, router]);
  return (
    <div className="flex min-h-dvh items-center justify-center text-fg-muted">
      <Spinner size={20} />
    </div>
  );
}
