"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

export type CampaignEvent = {
  type: "hello" | "funding" | "lifecycle" | "submission" | "judge_progress" | "results" | "settings" | string;
  campaign_id?: string;
  data: Record<string, unknown>;
  ts?: string;
};

const EVENT_TYPES = ["hello", "funding", "lifecycle", "submission", "judge_progress", "results", "settings"];

/** Judge run states after which nothing more changes (backend RunStatus). */
const RUN_FINISHED = ["completed", "failed", "cancelled"];

/**
 * Subscribe to a campaign's live event stream (Server-Sent Events, IR 2.4.4).
 *
 * - Invalidates the React Query caches each event affects, so every page refreshes itself.
 * - EventSource reconnects automatically; while disconnected the hook reports `live=false`
 *   and pages keep working with normal fetching.
 * - `onEvent` lets a page react directly (e.g. flash a funding number).
 */
export function useCampaignEvents(campaignId: string | null | undefined, onEvent?: (e: CampaignEvent) => void) {
  const qc = useQueryClient();
  const [live, setLive] = useState(false);
  const handler = useRef(onEvent);
  useEffect(() => {
    handler.current = onEvent;
  }, [onEvent]);

  useEffect(() => {
    if (!campaignId || typeof window === "undefined" || !("EventSource" in window)) return;
    const source = new EventSource(`/api/campaigns/${campaignId}/events`, { withCredentials: true });

    const receive = (type: string) => (msg: MessageEvent) => {
      let payload: CampaignEvent;
      try {
        const parsed = JSON.parse(msg.data);
        payload = { type, ...(parsed && typeof parsed === "object" ? parsed : {}), data: parsed?.data ?? parsed ?? {} };
      } catch {
        payload = { type, data: {} };
      }
      switch (type) {
        case "funding":
          qc.invalidateQueries({ queryKey: ["pitches", campaignId] });
          qc.invalidateQueries({ queryKey: ["pitch"] });
          qc.invalidateQueries({ queryKey: ["wallet", campaignId] });
          qc.invalidateQueries({ queryKey: ["campaign", campaignId] });
          qc.invalidateQueries({ queryKey: ["room"] });
          break;
        case "lifecycle":
        case "settings":
          qc.invalidateQueries({ queryKey: ["campaign", campaignId] });
          qc.invalidateQueries({ queryKey: ["me"] });
          qc.invalidateQueries({ queryKey: ["pitches", campaignId] });
          qc.invalidateQueries({ queryKey: ["room"] });
          // Participant pages that change with the campaign's status or settings.
          qc.invalidateQueries({ queryKey: ["pitch"] });
          qc.invalidateQueries({ queryKey: ["wallet", campaignId] });
          qc.invalidateQueries({ queryKey: ["submission"] });
          qc.invalidateQueries({ queryKey: ["coach-limits"] });
          qc.invalidateQueries({ queryKey: ["results", campaignId] });
          qc.invalidateQueries({ queryKey: ["notice", campaignId] });
          break;
        case "submission":
          qc.invalidateQueries({ queryKey: ["submission"] });
          qc.invalidateQueries({ queryKey: ["campaign", campaignId] });
          break;
        case "judge_progress":
          qc.invalidateQueries({ queryKey: ["judging", campaignId] });
          // A finished run can move the campaign on and change the integrity report.
          // Progress ticks only refresh the judging overview above.
          if (RUN_FINISHED.includes(String(payload.data.status ?? ""))) {
            qc.invalidateQueries({ queryKey: ["campaign", campaignId] });
            qc.invalidateQueries({ queryKey: ["integrity", campaignId] });
            qc.invalidateQueries({ queryKey: ["evaluation", campaignId] });
          }
          break;
        case "results":
          qc.invalidateQueries({ queryKey: ["results", campaignId] });
          qc.invalidateQueries({ queryKey: ["judging", campaignId] });
          qc.invalidateQueries({ queryKey: ["campaign", campaignId] });
          qc.invalidateQueries({ queryKey: ["me"] });
          break;
      }
      handler.current?.(payload);
    };

    for (const type of EVENT_TYPES) source.addEventListener(type, receive(type) as EventListener);
    source.onopen = () => setLive(true);
    source.onerror = () => setLive(false);
    return () => {
      source.close();
      setLive(false);
    };
  }, [campaignId, qc]);

  return { live };
}
