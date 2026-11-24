import { DestroyRef, Signal, effect, inject, signal } from '@angular/core';
import { QueryClient } from '@tanstack/angular-query';

export type CampaignEvent = {
  type: 'hello' | 'funding' | 'lifecycle' | 'submission' | 'judge_progress' | 'results' | 'settings' | string;
  campaign_id?: string;
  data: Record<string, unknown>;
  ts?: string;
};

const EVENT_TYPES = ['hello', 'funding', 'lifecycle', 'submission', 'judge_progress', 'results', 'settings'];

/** Judge run states after which nothing more changes (backend RunStatus). */
const RUN_FINISHED = ['completed', 'failed', 'cancelled'];

/**
 * Subscribe to a campaign's live event stream (Server-Sent Events, IR 2.4.4).
 * Call from a component's field initialiser (it needs the injection context).
 *
 * - Invalidates the query caches each event affects, so every page refreshes itself.
 * - EventSource reconnects automatically; while disconnected `live()` is false and pages
 *   keep working with normal fetching.
 * - `onEvent` lets a page react directly (e.g. flash a funding number).
 */
export function injectCampaignEvents(
  campaignId: Signal<string | null | undefined>,
  onEvent?: (e: CampaignEvent) => void,
): { live: Signal<boolean> } {
  const qc = inject(QueryClient);
  const live = signal(false);
  let source: EventSource | null = null;

  const close = () => {
    source?.close();
    source = null;
    live.set(false);
  };

  effect((onCleanup) => {
    const cid = campaignId();
    if (!cid || typeof window === 'undefined' || !('EventSource' in window)) return;
    const es = new EventSource(`/api/campaigns/${cid}/events`, { withCredentials: true });
    source = es;
    const invalidate = (...keys: unknown[][]) => {
      for (const queryKey of keys) void qc.invalidateQueries({ queryKey });
    };

    const receive = (type: string) => (msg: MessageEvent) => {
      let payload: CampaignEvent;
      try {
        const parsed = JSON.parse(msg.data);
        payload = { type, ...(parsed && typeof parsed === 'object' ? parsed : {}), data: parsed?.data ?? parsed ?? {} };
      } catch {
        payload = { type, data: {} };
      }
      switch (type) {
        case 'funding':
          invalidate(['pitches', cid], ['pitch'], ['wallet', cid], ['campaign', cid], ['room']);
          break;
        case 'lifecycle':
        case 'settings':
          invalidate(
            ['campaign', cid],
            ['me'],
            ['pitches', cid],
            ['room'],
            // Participant pages that change with the campaign's status or settings.
            ['pitch'],
            ['wallet', cid],
            ['submission'],
            ['coach-limits'],
            ['results', cid],
            ['notice', cid],
          );
          break;
        case 'submission':
          invalidate(['submission'], ['campaign', cid]);
          break;
        case 'judge_progress':
          invalidate(['judging', cid]);
          // A finished run can move the campaign on and change the integrity report.
          // Progress ticks only refresh the judging overview above.
          if (RUN_FINISHED.includes(String(payload.data['status'] ?? ''))) {
            invalidate(['campaign', cid], ['integrity', cid], ['evaluation', cid]);
          }
          break;
        case 'results':
          invalidate(['results', cid], ['judging', cid], ['campaign', cid], ['me']);
          break;
      }
      onEvent?.(payload);
    };

    for (const type of EVENT_TYPES) es.addEventListener(type, receive(type) as EventListener);
    es.onopen = () => live.set(true);
    es.onerror = () => live.set(false);
    onCleanup(close);
  });

  inject(DestroyRef).onDestroy(close);
  return { live };
}
