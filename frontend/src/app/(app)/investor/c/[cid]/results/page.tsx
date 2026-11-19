"use client";

import { useParams } from "next/navigation";
import { ResultsView } from "@/components/participant/results-view";

export default function Page() {
  const { cid } = useParams<{ cid: string }>();
  return <ResultsView cid={cid} role="investor" />;
}
