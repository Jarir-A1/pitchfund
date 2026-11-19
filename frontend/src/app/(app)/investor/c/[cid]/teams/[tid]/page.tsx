"use client";

import { useParams } from "next/navigation";
import { PitchPage } from "@/components/participant/pitch-page";

export default function Page() {
  const { cid, tid } = useParams<{ cid: string; tid: string }>();
  return <PitchPage cid={cid} tid={tid} role="investor" />;
}
