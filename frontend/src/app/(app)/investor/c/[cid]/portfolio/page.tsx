"use client";

import { useParams } from "next/navigation";
import { WalletView } from "@/components/participant/wallet-view";

export default function Page() {
  const { cid } = useParams<{ cid: string }>();
  return <WalletView cid={cid} role="investor" />;
}
