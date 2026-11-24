export const CAMPAIGN_TABS = ['overview', 'teams', 'investors', 'rubric', 'settings', 'integrity', 'audit', 'controls'] as const;
export type CampaignTab = (typeof CAMPAIGN_TABS)[number];

export function campaignHref(id: string, tab?: string): string {
  return tab && tab !== 'overview' ? `/lecturer/campaigns/${id}?tab=${tab}` : `/lecturer/campaigns/${id}`;
}

export function judgingHref(id: string): string {
  return `/lecturer/campaigns/${id}/judging`;
}

/** The API names where a setup step leads ('rubric', 'controls', 'judging' ...). Turn that into a route. */
export function stepHref(id: string, target: string): string {
  if (target === 'judging' || target === 'awards') return judgingHref(id);
  if (target === 'brief') return campaignHref(id, 'rubric');
  if (target === 'clone') return `/lecturer/campaigns/new?from=${id}`;
  if ((CAMPAIGN_TABS as readonly string[]).includes(target)) return campaignHref(id, target);
  return campaignHref(id);
}

/** Split "/path?a=1" into what routerLink and queryParams need. */
export function splitHref(href: string): { path: string; query: Record<string, string> | null } {
  const [path, qs] = href.split('?');
  return { path, query: qs ? Object.fromEntries(new URLSearchParams(qs).entries()) : null };
}
