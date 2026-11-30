import { DestroyRef, Signal, effect, inject, signal } from '@angular/core';
import { QueryClient } from '@tanstack/angular-query';
import { Api, ApiError } from './api';

/** One change the pulse reported. `data` is always empty: the pulse never carries data. */
export type CampaignEvent = {
  type: 'funding' | 'lifecycle' | 'submission' | 'judge_progress' | 'results' | 'settings' | string;
  campaign_id?: string;
  data: Record<string, unknown>;
  ts?: string;
};

/** What GET /api/campaigns/{id}/pulse returns: change counters only, never amounts or names. */
type Pulse = {
  seq: number;
  types?: Partial<Record<'funding' | 'lifecycle' | 'submission' | 'judge' | 'results' | 'settings', number>>;
  ts?: string;
};

/** How often a visible page checks for changes, and the longest wait after repeated errors. */
const PULSE_MS = 4000;
const MAX_BACKOFF_MS = 30000;

/**
 * Live campaign updates by "pulse" polling.
 *
 * Every few seconds, while the browser tab is visible, the page asks the API for a tiny set of
 * change counters (one indexed row in PostgreSQL). When a counter has moved since the last
 * check, the cached queries that depend on it are refreshed, so every page updates itself.
 *
 * Why polling and not a permanent stream: Flask and AWS Lambda serve short requests well and
 * long-lived connections badly (API Gateway closes requests after about 30 seconds), and a
 * counter check is cheaper than holding a connection open per viewer. Hidden tabs do not poll.
 *
 * Call it from a component's field initialiser (it needs the injection context). `onEvent` lets a
 * page react directly, for example to flash a funding number. `live()` is true while pulses work.
 */
export function injectCampaignEvents(
  campaignId: Signal<string | null | undefined>,
  onEvent?: (e: CampaignEvent) => void,
): { live: Signal<boolean> } {
  const api = inject(Api);
  const qc = inject(QueryClient);
  const live = signal(false);

  let timer: ReturnType<typeof setTimeout> | null = null;
  let generation = 0; // bumps when the campaign changes, so late answers are ignored
  let last: Pulse | null = null;
  let failures = 0;

  const clearTimer = () => {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  };

  /** Refresh every query listed for the counters that moved (each key once). */
  const refresh = (cid: string, moved: string[]) => {
    const keys = new Map<string, unknown[]>();
    const add = (...list: unknown[][]) => list.forEach((k) => keys.set(JSON.stringify(k), k));
    for (const type of moved) {
      switch (type) {
        case 'funding':
          add(['pitches', cid], ['pitch'], ['wallet', cid], ['campaign', cid], ['room']);
          break;
        case 'lifecycle':
        case 'settings':
          add(
            ['campaign', cid], ['me'], ['pitches', cid], ['room'], ['pitch'], ['wallet', cid],
            ['submission'], ['coach-limits'], ['results', cid], ['notice', cid],
          );
          break;
        case 'submission':
          add(['submission'], ['campaign', cid], ['room']);
          break;
        case 'judge':
          // Only queries on screen refetch; the others are just marked stale.
          add(['judging', cid], ['campaign', cid], ['integrity', cid], ['evaluation', cid]);
          break;
        case 'results':
          add(['results', cid], ['judging', cid], ['campaign', cid], ['me']);
          break;
      }
    }
    for (const queryKey of keys.values()) void qc.invalidateQueries({ queryKey });
    for (const type of moved) {
      onEvent?.({ type: type === 'judge' ? 'judge_progress' : type, campaign_id: cid, data: {} });
    }
  };

  const schedule = (cid: string, gen: number, delay: number) => {
    clearTimer();
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return; // resumes on return
    timer = setTimeout(() => void tick(cid, gen), delay);
  };

  const tick = async (cid: string, gen: number) => {
    timer = null;
    try {
      const pulse = await api.get<Pulse>(`/campaigns/${cid}/pulse`);
      if (gen !== generation) return;
      failures = 0;
      live.set(true);
      if (last && pulse.seq !== last.seq) {
        const before = last.types ?? {};
        const now = pulse.types ?? {};
        const moved = Object.keys(now).filter((t) => now[t as keyof typeof now] !== before[t as keyof typeof before]);
        // A change we may not see in detail (e.g. hidden funding) still refreshes the campaign.
        refresh(cid, moved.length ? moved : ['lifecycle']);
      }
      last = pulse;
      schedule(cid, gen, PULSE_MS);
    } catch (err) {
      if (gen !== generation) return;
      live.set(false);
      // Signed out (401: the app shell takes over) or no longer allowed here (403/404): stop.
      if (err instanceof ApiError && [401, 403, 404].includes(err.status)) return;
      failures += 1;
      schedule(cid, gen, Math.min(MAX_BACKOFF_MS, PULSE_MS * 2 ** failures));
    }
  };

  const onVisibility = () => {
    const cid = campaignId();
    if (!cid) return;
    if (document.visibilityState === 'visible') void tick(cid, generation);
    else clearTimer();
  };
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVisibility);

  effect((onCleanup) => {
    const cid = campaignId();
    generation += 1;
    last = null;
    failures = 0;
    live.set(false);
    clearTimer();
    if (!cid) return;
    const gen = generation;
    void tick(cid, gen);
    onCleanup(() => {
      generation += 1;
      clearTimer();
    });
  });

  inject(DestroyRef).onDestroy(() => {
    generation += 1;
    clearTimer();
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisibility);
  });
  return { live };
}
