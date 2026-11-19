"use client";

import { useParams, usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import type { Me } from "@/lib/auth";

const KEY = "pitchfund.lastCampaign";

/**
 * Which campaign the shell is "in": the one in the URL, else the last one visited,
 * else the user's first live membership. Lets the sidebar link to campaign pages.
 */
export function useActiveCampaignId(me: Me | null | undefined): string | null {
  const params = useParams<{ id?: string; cid?: string }>();
  const pathname = usePathname();
  const fromUrl = params?.cid ?? (pathname.startsWith("/lecturer/campaigns/") ? params?.id : undefined) ?? null;
  const [remembered, setRemembered] = useState<string | null>(null);

  useEffect(() => {
    try {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- syncing with browser storage / navigation after mount (not available during server rendering)
      setRemembered(localStorage.getItem(KEY));
    } catch {
      /* storage unavailable */
    }
  }, []);

  useEffect(() => {
    if (fromUrl && fromUrl !== "new") {
      try {
        localStorage.setItem(KEY, fromUrl);
      } catch {
        /* ignore */
      }
      // eslint-disable-next-line react-hooks/set-state-in-effect -- syncing with browser storage / navigation after mount (not available during server rendering)
      setRemembered(fromUrl);
    }
  }, [fromUrl]);

  if (fromUrl && fromUrl !== "new") return fromUrl;
  const ids = new Set((me?.memberships ?? []).map((m) => m.campaign_id));
  if (remembered && ids.has(remembered)) return remembered;
  const live = me?.memberships.find((m) => ["open", "funding", "locked", "review"].includes(m.status));
  return live?.campaign_id ?? me?.memberships[0]?.campaign_id ?? null;
}
