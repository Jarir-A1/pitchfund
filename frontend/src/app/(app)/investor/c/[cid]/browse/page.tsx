"use client";

import { useParams } from "next/navigation";
import { BrowsePage } from "@/components/participant/browse-page";

export default function Page() {
  const { cid } = useParams<{ cid: string }>();
  return <BrowsePage cid={cid} role="investor" />;
}
