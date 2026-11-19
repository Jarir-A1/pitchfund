"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight, Compass, Ellipsis, Lock, LogOut, Menu as MenuIcon, Moon, RefreshCw, Sun, UserRound, Users, X } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { IconButton } from "@/components/ui/button";
import { useConfirm } from "@/components/ui/dialog";
import { Avatar } from "@/components/ui/identity";
import { Menu, MenuContent, MenuItem, MenuLabel, MenuSeparator, MenuTrigger } from "@/components/ui/menu";
import { api, errorMessage } from "@/lib/api";
import { homeFor, loadSignedInUser, ROLE_LABEL, useSignOut, type Me } from "@/lib/auth";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { useActiveCampaignId } from "./campaign-context";
import { CrumbsProvider, useCrumbState } from "./crumbs";
import { GuidedTour } from "./guided-tour";
import { navFor, type NavGroup } from "./nav";

type DemoAccount = { demo_key: string; full_name: string; role: string; role_label: string; email: string; blurb: string };
type DemoAccounts = { accounts: DemoAccount[]; demo_password: string };

export function AppShell({ me, children }: { me: Me; children: ReactNode }) {
  return (
    <CrumbsProvider>
      <ShellInner me={me}>{children}</ShellInner>
    </CrumbsProvider>
  );
}

function ShellInner({ me, children }: { me: Me; children: ReactNode }) {
  const pathname = usePathname();
  const [navOpen, setNavOpen] = useState(false);
  const [tourOpen, setTourOpen] = useState(false);
  const cid = useActiveCampaignId(me);
  const membership = me.memberships.find((m) => m.campaign_id === cid) ?? null;
  const groups = navFor(me.user.role, cid, membership?.status);

  // eslint-disable-next-line react-hooks/set-state-in-effect -- syncing with browser storage / navigation after mount (not available during server rendering)
  useEffect(() => setNavOpen(false), [pathname]);

  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[var(--sidebar-w)_minmax(0,1fr)]">
      {/* Sidebar: static on desktop, a drawer on small screens */}
      <aside
        className={cn(
          "fixed inset-y-0 left-0 z-40 flex w-[var(--sidebar-w)] flex-col border-r border-line bg-surface-2 transition-transform duration-200 lg:sticky lg:top-0 lg:h-dvh lg:translate-x-0",
          navOpen ? "translate-x-0 shadow-pop" : "-translate-x-full",
        )}
        aria-label="Main navigation"
      >
        <Sidebar me={me} groups={groups} pathname={pathname} cid={cid} membershipStatus={membership?.status ?? null} onClose={() => setNavOpen(false)} />
      </aside>
      {navOpen && <div className="fixed inset-0 z-30 bg-[var(--scrim)] lg:hidden" onClick={() => setNavOpen(false)} aria-hidden />}

      <div className="flex min-w-0 flex-col">
        <Topbar me={me} cid={cid} onOpenNav={() => setNavOpen(true)} onOpenTour={() => setTourOpen(true)} />
        <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[var(--content-wide)] flex-1 px-4 pb-16 pt-6 focus:outline-none sm:px-6 lg:px-8">
          {children}
        </main>
      </div>

      {me.demo_mode && <GuidedTour open={tourOpen} onOpenChange={setTourOpen} me={me} />}
      {me.demo_mode && !tourOpen && (
        <button
          type="button"
          onClick={() => setTourOpen(true)}
          className="no-print fixed bottom-5 right-5 z-30 hidden items-center gap-2 rounded-full border border-line bg-surface px-3.5 py-2 text-[13px] font-medium text-fg shadow-pop hover:bg-surface-3 sm:inline-flex"
        >
          <Compass className="size-4 text-link" aria-hidden />
          Guided tour
        </button>
      )}
    </div>
  );
}

function Sidebar({
  me,
  groups,
  pathname,
  cid,
  membershipStatus,
  onClose,
}: {
  me: Me;
  groups: NavGroup[];
  pathname: string;
  cid: string | null;
  membershipStatus: string | null;
  onClose: () => void;
}) {
  const membership = me.memberships.find((m) => m.campaign_id === cid);
  return (
    <>
      <div className="flex h-[var(--topbar-h)] items-center gap-2.5 border-b border-line px-4">
        <Link href={homeFor(me)} className="flex items-center gap-2.5 no-underline hover:no-underline">
          <span className="inline-flex size-7 items-center justify-center rounded-[var(--r)] bg-primary text-[12px] font-bold tracking-tight text-on-fill">PF</span>
          <span className="leading-tight">
            <span className="block text-[14px] font-semibold text-fg">PitchFund</span>
            <span className="block text-[11.5px] text-fg-subtle">{ROLE_LABEL[me.user.role]}</span>
          </span>
        </Link>
        <IconButton label="Close navigation" size="sm" className="ml-auto lg:hidden" onClick={onClose}>
          <X />
        </IconButton>
      </div>

      <nav className="flex-1 overflow-y-auto px-3 py-4">
        {groups.map((group) => (
          <div key={group.title} className="mb-5">
            <div className="mb-1.5 px-2 text-[11px] font-semibold uppercase tracking-[0.07em] text-fg-subtle">{group.title}</div>
            <ul className="space-y-0.5">
              {group.items.map((item) => {
                const [itemPath, itemQuery] = item.href.split("?");
                // Items that point at a tab of another page (e.g. ?tab=audit) are shortcuts:
                // never highlight them, so only the page's own item is marked as current.
                // An exact `match` entry still marks such an item (e.g. /student?join=1 on /student).
                const active =
                  (item.match?.includes(pathname) ?? false) ||
                  (!itemQuery &&
                    (pathname === itemPath || (item.match ?? []).some((m) => m !== itemPath && pathname.startsWith(m))));
                const Icon = item.icon;
                return (
                  <li key={item.key}>
                    <Link
                      href={item.href}
                      aria-current={active ? "page" : undefined}
                      className={cn(
                        "group flex h-9 items-center gap-2.5 rounded-[var(--r)] px-2 text-[13.5px] font-medium no-underline hover:no-underline",
                        active ? "bg-surface text-fg shadow-1 ring-1 ring-line" : "text-fg-muted hover:bg-surface-3 hover:text-fg",
                      )}
                    >
                      <Icon className={cn("size-4", active ? "text-link" : "text-fg-subtle group-hover:text-fg-muted")} aria-hidden />
                      <span className="flex-1 truncate">{item.label}</span>
                      {item.lockedHint && (
                        <span title={item.lockedHint}>
                          <Lock className="size-3.5 text-fg-subtle" aria-label={item.lockedHint} />
                        </span>
                      )}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>

      {membership && me.user.role !== "admin" && (
        <div className="mx-3 mb-3 rounded-[var(--r-lg)] border border-line bg-surface p-3">
          <div className="flex items-center justify-between gap-2">
            <StatusBadge status={membershipStatus ?? membership.status} />
            {me.memberships.length > 1 ? (
              <Link href={me.user.role === "lecturer" ? "/lecturer" : `/${me.user.role}?pick=1`} className="text-[12px]">
                Switch
              </Link>
            ) : (
              me.user.role === "student" && (
                <Link href="/student?join=1" className="text-[12px]">
                  {membership.team_id ? "Join another team" : "Join a team"}
                </Link>
              )
            )}
          </div>
          <div className="mt-2 line-clamp-2 text-[13px] font-semibold leading-snug text-fg">{membership.title}</div>
          {membership.team_name && <div className="mt-0.5 text-[12px] text-fg-muted">{membership.team_name}</div>}
        </div>
      )}

      <div className="border-t border-line p-3">
        <AccountMenu me={me} align="start" />
      </div>
    </>
  );
}

function Topbar({ me, cid, onOpenNav, onOpenTour }: { me: Me; cid: string | null; onOpenNav: () => void; onOpenTour: () => void }) {
  const crumbs = useCrumbState();
  const { resolved, toggle } = useTheme();
  const showWallet = (me.user.role === "student" || me.user.role === "investor") && cid;
  const wallet = useQuery<{ balance: number; opening_balance?: number }>({
    queryKey: ["wallet", cid],
    queryFn: () => api.get(`/campaigns/${cid}/wallet`),
    enabled: !!showWallet,
    staleTime: 10_000,
  });

  return (
    <header className="no-print sticky top-0 z-20 flex h-[var(--topbar-h)] items-center gap-2 border-b border-line bg-[color-mix(in_srgb,var(--bg)_88%,transparent)] px-3 backdrop-blur sm:px-5">
      <IconButton label="Open navigation" className="lg:hidden" onClick={onOpenNav}>
        <MenuIcon />
      </IconButton>
      <nav aria-label="Breadcrumb" className="min-w-0 flex-1">
        <ol className="flex min-w-0 items-center gap-1 text-[13.5px]">
          <li className="hidden shrink-0 sm:block">
            <Link href={homeFor(me)} className="text-fg-muted hover:text-fg">
              {ROLE_LABEL[me.user.role]}
            </Link>
          </li>
          {crumbs.map((c, i) => (
            <li key={`${c.label}-${i}`} className="flex min-w-0 items-center gap-1">
              <ChevronRight className="hidden size-3.5 shrink-0 text-fg-subtle sm:block" aria-hidden />
              {c.href && i < crumbs.length - 1 ? (
                <Link href={c.href} className="truncate text-fg-muted hover:text-fg">
                  {c.label}
                </Link>
              ) : (
                <span className="truncate font-medium text-fg" aria-current={i === crumbs.length - 1 ? "page" : undefined}>
                  {c.label}
                </span>
              )}
            </li>
          ))}
        </ol>
      </nav>
      {showWallet && wallet.data && (
        <Link
          href={me.user.role === "student" ? `/student/c/${cid}/wallet` : `/investor/c/${cid}/portfolio`}
          className="hidden items-center gap-1.5 rounded-[var(--r)] border border-funding-line bg-funding-soft px-2.5 py-1 text-[12.5px] font-semibold text-funding no-underline hover:no-underline sm:inline-flex"
          title="Virtual dollars you can still invest"
        >
          <span className="num">V${new Intl.NumberFormat("en-MY").format(wallet.data.balance)}</span>
          <span className="font-normal text-fg-muted">left</span>
        </Link>
      )}
      <IconButton label={resolved === "dark" ? "Use light theme" : "Use dark theme"} onClick={toggle}>
        {resolved === "dark" ? <Sun /> : <Moon />}
      </IconButton>
      {me.demo_mode && (
        <IconButton label="Open the guided tour" onClick={onOpenTour}>
          <Compass />
        </IconButton>
      )}
      <AccountMenu me={me} compact />
    </header>
  );
}

function AccountMenu({ me, compact, align = "end" }: { me: Me; compact?: boolean; align?: "start" | "end" }) {
  const signOut = useSignOut();
  const router = useRouter();
  const qc = useQueryClient();
  const confirm = useConfirm();
  const { resolved, toggle } = useTheme();
  const demoAccounts = useQuery<DemoAccounts>({
    queryKey: ["demo-accounts"],
    queryFn: () => api.get("/demo/accounts"),
    enabled: me.demo_mode,
    staleTime: 300_000,
  });
  const switchAccount = useMutation({
    mutationFn: (demo_key: string) => api.post<Me>("/demo/switch", { demo_key }),
    onSuccess: async () => {
      const fresh = await loadSignedInUser(qc);
      toast.success(`Signed in as ${fresh?.user.full_name}`, { description: fresh ? ROLE_LABEL[fresh.user.role] : undefined });
      router.replace(homeFor(fresh));
    },
    onError: (err) => toast.error(errorMessage(err)),
  });
  const resetDemo = useMutation({
    mutationFn: () => api.post("/demo/reset"),
    onSuccess: async () => {
      toast.success("Demo data reset", { description: "Everything is back to the starting point." });
      const fresh = await loadSignedInUser(qc);
      router.replace(homeFor(fresh));
    },
    onError: (err) => toast.error(errorMessage(err)),
  });

  return (
    <Menu>
      <MenuTrigger asChild>
        {compact ? (
          <button type="button" aria-label="Account menu" className="ml-1 rounded-full ring-offset-2 focus-visible:ring-2 focus-visible:ring-focus">
            <Avatar name={me.user.full_name} size="sm" />
          </button>
        ) : (
          <button type="button" className="flex w-full items-center gap-2.5 rounded-[var(--r)] p-1.5 text-left hover:bg-surface-3">
            <Avatar name={me.user.full_name} size="sm" />
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[13px] font-semibold text-fg">{me.user.full_name}</span>
              <span className="block truncate text-[12px] text-fg-subtle">{me.user.email}</span>
            </span>
            <Ellipsis className="size-4 text-fg-subtle" aria-hidden />
          </button>
        )}
      </MenuTrigger>
      <MenuContent align={align} className="w-[280px]">
        <MenuLabel>
          Signed in as {me.user.full_name}
          {me.impersonating && <Badge tone="warning" className="ml-1.5">demo switch</Badge>}
        </MenuLabel>
        <MenuItem icon={<UserRound />} onSelect={() => router.push("/profile")}>
          My profile
        </MenuItem>
        <MenuItem icon={resolved === "dark" ? <Sun /> : <Moon />} onSelect={toggle}>
          {resolved === "dark" ? "Light theme" : "Dark theme"}
        </MenuItem>
        {me.demo_mode && (demoAccounts.data?.accounts.length ?? 0) > 0 && (
          <>
            <MenuSeparator />
            <MenuLabel>Switch demo account</MenuLabel>
            {demoAccounts.data!.accounts.map((a) => (
              <MenuItem
                key={a.demo_key}
                icon={<Users />}
                checked={a.email.toLowerCase() === me.user.email.toLowerCase()}
                onSelect={() => switchAccount.mutate(a.demo_key)}
              >
                {a.full_name} · {a.role_label}
              </MenuItem>
            ))}
            <MenuItem
              icon={<RefreshCw />}
              onSelect={async () => {
                const { confirmed } = await confirm({
                  title: "Reset the demo?",
                  message: "All demo data goes back to the starting point: new campaigns, teams, investments, uploads and judging results are removed. You stay signed in.",
                  confirmLabel: "Reset everything",
                  tone: "danger",
                });
                if (confirmed) resetDemo.mutate();
              }}
            >
              Reset demo data
            </MenuItem>
          </>
        )}
        <MenuSeparator />
        <MenuItem icon={<LogOut />} danger onSelect={() => void signOut()}>
          Sign out
        </MenuItem>
      </MenuContent>
    </Menu>
  );
}
