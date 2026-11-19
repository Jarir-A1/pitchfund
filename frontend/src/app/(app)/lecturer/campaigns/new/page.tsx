"use client";

import { Suspense } from "react";
import { CampaignWizard } from "@/components/campaign/wizard";
import { Skeleton } from "@/components/ui/feedback";

export default function Page() {
  return (
    <Suspense fallback={<Skeleton className="h-64 w-full" />}>
      <CampaignWizard />
    </Suspense>
  );
}
