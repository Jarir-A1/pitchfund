"use client";

import { useParams } from "next/navigation";
import { StudentRoomPage } from "@/components/participant/room/room-page";

export default function Page() {
  const { cid } = useParams<{ cid: string }>();
  return <StudentRoomPage cid={cid} />;
}
