import {
  Activity,
  Briefcase,
  FlaskConical,
  LayoutGrid,
  Megaphone,
  Scale,
  Search,
  Server,
  Trophy,
  UserRound,
  Users,
  Wallet,
  type LucideIcon,
} from "lucide-react";
import type { Role } from "@/lib/auth";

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
  const account: NavGroup = { title: "Account", items: [{ key: "profile", label: "My profile", href: "/profile", icon: UserRound }] };

  if (role === "admin") {
    return [
      {
        title: "Platform",
        items: [
          { key: "lecturers", label: "Lecturer accounts", href: "/admin", icon: Users, match: ["/admin"] },
          { key: "system", label: "System status", href: "/admin/system", icon: Server, match: ["/admin/system"] },
        ],
      },
      account,
    ];
  }

  if (role === "lecturer") {
    const judgingLocked = campaignStatus && ["draft", "open", "funding"].includes(campaignStatus);
    const campaignItems: NavItem[] = cid
      ? [
          { key: "campaign", label: "Campaign", href: `/lecturer/campaigns/${cid}`, icon: Megaphone, match: [`/lecturer/campaigns/${cid}`] },
          {
            key: "judging",
            label: "Judging",
            href: `/lecturer/campaigns/${cid}/judging`,
            icon: Scale,
            match: [`/lecturer/campaigns/${cid}/judging`],
            lockedHint: judgingLocked ? "Unlocks when the campaign is locked" : undefined,
          },
          {
            key: "evaluation",
            label: "Evaluation lab",
            href: `/lecturer/campaigns/${cid}/evaluation`,
            icon: FlaskConical,
            match: [`/lecturer/campaigns/${cid}/evaluation`],
          },
          { key: "activity", label: "Audit log", href: `/lecturer/campaigns/${cid}?tab=audit`, icon: Activity },
        ]
      : [];
    return [
      { title: "Workspace", items: [{ key: "dashboard", label: "Dashboard", href: "/lecturer", icon: LayoutGrid, match: ["/lecturer"] }] },
      ...(campaignItems.length ? [{ title: "This campaign", items: campaignItems }] : []),
      account,
    ];
  }

  if (role === "student") {
    if (!cid) return [{ title: "Start", items: [{ key: "join", label: "Join a team", href: "/student?join=1", icon: Briefcase, match: ["/student"] }] }, account];
    return [
      {
        title: "My team",
        items: [
          { key: "room", label: "Project room", href: `/student/c/${cid}/room`, icon: Briefcase },
          { key: "results", label: "Results", href: `/student/c/${cid}/results`, icon: Trophy },
        ],
      },
      {
        title: "Campaign",
        items: [
          { key: "browse", label: "Browse teams", href: `/student/c/${cid}/browse`, icon: Search, match: [`/student/c/${cid}/browse`, `/student/c/${cid}/teams`] },
          { key: "wallet", label: "My wallet", href: `/student/c/${cid}/wallet`, icon: Wallet },
        ],
      },
      account,
    ];
  }

  // investor
  if (!cid) return [account];
  return [
    {
      title: "Investing",
      items: [
        { key: "browse", label: "Browse teams", href: `/investor/c/${cid}/browse`, icon: Search, match: [`/investor/c/${cid}/browse`, `/investor/c/${cid}/teams`] },
        { key: "portfolio", label: "My portfolio", href: `/investor/c/${cid}/portfolio`, icon: Wallet },
        { key: "results", label: "Results", href: `/investor/c/${cid}/results`, icon: Trophy },
      ],
    },
    account,
  ];
}
