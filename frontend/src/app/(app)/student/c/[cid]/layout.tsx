import type { ReactNode } from "react";
import { CampaignLayoutGuard } from "@/components/participant/campaign-layout-guard";

export default function Layout({ children }: { children: ReactNode }) {
  return <CampaignLayoutGuard>{children}</CampaignLayoutGuard>;
}
