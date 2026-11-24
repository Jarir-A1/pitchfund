import {
  LucideActivity,
  LucideBriefcase,
  LucideFlaskConical,
  LucideLayoutGrid,
  LucideMegaphone,
  LucideScale,
  LucideSearch,
  LucideServer,
  LucideTrophy,
  LucideUserRound,
  LucideUsers,
  LucideWallet,
  type LucideIcon,
} from '@lucide/angular';
import type { Role } from '../core/auth';

export type NavItem = {
  key: string;
  label: string;
  href: string;
  icon: LucideIcon;
  /** Shows a lock and a hint when the page is not usable yet. */
  lockedHint?: string;
  /** Highlight when the pathname starts with any of these. */
  match?: string[];
};
export type NavGroup = { title: string; items: NavItem[] };

/**
 * Navigation per role. `cid` is the campaign in context (from the URL or the last one
 * visited); items that need a campaign are hidden when there is none.
 */
export function navFor(role: Role, cid: string | null, campaignStatus?: string | null): NavGroup[] {
  const account: NavGroup = { title: 'Account', items: [{ key: 'profile', label: 'My profile', href: '/profile', icon: LucideUserRound }] };

  if (role === 'admin') {
    return [
      {
        title: 'Platform',
        items: [
          { key: 'lecturers', label: 'Lecturer accounts', href: '/admin', icon: LucideUsers, match: ['/admin'] },
          { key: 'system', label: 'System status', href: '/admin/system', icon: LucideServer, match: ['/admin/system'] },
        ],
      },
      account,
    ];
  }

  if (role === 'lecturer') {
    const judgingLocked = !!campaignStatus && ['draft', 'open', 'funding'].includes(campaignStatus);
    const campaignItems: NavItem[] = cid
      ? [
          { key: 'campaign', label: 'Campaign', href: `/lecturer/campaigns/${cid}`, icon: LucideMegaphone, match: [`/lecturer/campaigns/${cid}`] },
          {
            key: 'judging',
            label: 'Judging',
            href: `/lecturer/campaigns/${cid}/judging`,
            icon: LucideScale,
            match: [`/lecturer/campaigns/${cid}/judging`],
            lockedHint: judgingLocked ? 'Unlocks when the campaign is locked' : undefined,
          },
          {
            key: 'evaluation',
            label: 'Evaluation lab',
            href: `/lecturer/campaigns/${cid}/evaluation`,
            icon: LucideFlaskConical,
            match: [`/lecturer/campaigns/${cid}/evaluation`],
          },
          { key: 'activity', label: 'Audit log', href: `/lecturer/campaigns/${cid}?tab=audit`, icon: LucideActivity },
        ]
      : [];
    return [
      { title: 'Workspace', items: [{ key: 'dashboard', label: 'Dashboard', href: '/lecturer', icon: LucideLayoutGrid, match: ['/lecturer'] }] },
      ...(campaignItems.length ? [{ title: 'This campaign', items: campaignItems }] : []),
      account,
    ];
  }

  if (role === 'student') {
    if (!cid) {
      return [{ title: 'Start', items: [{ key: 'join', label: 'Join a team', href: '/student?join=1', icon: LucideBriefcase, match: ['/student'] }] }, account];
    }
    return [
      {
        title: 'My team',
        items: [
          { key: 'room', label: 'Project room', href: `/student/c/${cid}/room`, icon: LucideBriefcase },
          { key: 'results', label: 'Results', href: `/student/c/${cid}/results`, icon: LucideTrophy },
        ],
      },
      {
        title: 'Campaign',
        items: [
          {
            key: 'browse',
            label: 'Browse teams',
            href: `/student/c/${cid}/browse`,
            icon: LucideSearch,
            match: [`/student/c/${cid}/browse`, `/student/c/${cid}/teams`],
          },
          { key: 'wallet', label: 'My wallet', href: `/student/c/${cid}/wallet`, icon: LucideWallet },
        ],
      },
      account,
    ];
  }

  // investor
  if (!cid) return [account];
  return [
    {
      title: 'Investing',
      items: [
        {
          key: 'browse',
          label: 'Browse teams',
          href: `/investor/c/${cid}/browse`,
          icon: LucideSearch,
          match: [`/investor/c/${cid}/browse`, `/investor/c/${cid}/teams`],
        },
        { key: 'portfolio', label: 'My portfolio', href: `/investor/c/${cid}/portfolio`, icon: LucideWallet },
        { key: 'results', label: 'Results', href: `/investor/c/${cid}/results`, icon: LucideTrophy },
      ],
    },
    account,
  ];
}

/** Whether a sidebar item is the current page. */
export function isActive(item: NavItem, pathname: string): boolean {
  const [itemPath, itemQuery] = item.href.split('?');
  // Items that point at a tab of another page (e.g. ?tab=audit) are shortcuts: never
  // highlight them, so only the page's own item is marked as current. An exact `match`
  // entry still marks such an item (e.g. /student?join=1 on /student).
  return (
    (item.match?.includes(pathname) ?? false) ||
    (!itemQuery && (pathname === itemPath || (item.match ?? []).some((m) => m !== itemPath && pathname.startsWith(m))))
  );
}

/** Split "/path?a=1" into the parts routerLink needs. */
export function linkParts(href: string): { path: string; query: Record<string, string> | null } {
  const [path, qs] = href.split('?');
  if (!qs) return { path, query: null };
  return { path, query: Object.fromEntries(new URLSearchParams(qs).entries()) };
}
