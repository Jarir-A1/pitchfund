"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Briefcase, ChevronRight, Users } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";
import { Crumbs } from "@/components/shell/crumbs";
import { StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { Field, Input } from "@/components/ui/field";
import { PageHeader } from "@/components/ui/page";
import { api, ApiError } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { ME_KEY, useMe, type Me, type Membership } from "@/lib/auth";

type JoinOut = components["schemas"]["JoinTeamOut"];

function PageSkeleton() {
  return (
    <div className="mx-auto max-w-[520px] space-y-4 pt-10">
      <Skeleton className="h-8 w-48" />
      <Skeleton className="h-40" />
    </div>
  );
}

export default function StudentHomePage() {
  return (
    <Suspense fallback={<PageSkeleton />}>
      <StudentHome />
    </Suspense>
  );
}

/**
 * /student: the campaign picker and the join form.
 * With exactly one campaign where the student is in a team, it opens that room directly,
 * unless the URL asks for the picker (?pick=1) or the join form (?join=1).
 */
function StudentHome() {
  const router = useRouter();
  const params = useSearchParams();
  const { data: me } = useMe();
  const joinFirst = params.get("join") === "1";
  const picking = params.get("pick") === "1";

  const usable = me?.memberships.filter((m) => m.status !== "archived" && !!m.team_id) ?? [];
  const target = usable.length === 1 && !joinFirst && !picking ? usable[0].campaign_id : null;
  useEffect(() => {
    if (target) router.replace(`/student/c/${target}/room`);
  }, [target, router]);

  if (!me || target) return <PageSkeleton />;

  const firstName = me.user.full_name.split(" ")[0];
  // Live campaigns first, archived ones after.
  const memberships = [...me.memberships].sort((a, b) => Number(a.status === "archived") - Number(b.status === "archived"));

  if (memberships.length === 0) {
    return (
      <>
        <Crumbs items={[{ label: "Join your team" }]} />
        <div className="mx-auto max-w-[560px]">
          <PageHeader title={`Welcome, ${firstName}`} description="You are not in a team yet. Join one to see your pitch room." />
          <JoinCard me={me} title="Join your team" autoFocus />
          <JoinHelp />
        </div>
      </>
    );
  }

  return (
    <>
      <Crumbs items={[{ label: joinFirst ? "Join a team" : "My campaigns" }]} />
      <div className="mx-auto max-w-[560px] space-y-5">
        {joinFirst ? (
          <>
            <PageHeader title="Join a team" description="Enter the join code of the team you want to join." className="mb-0" />
            <div>
              <JoinCard me={me} title="Join a team" autoFocus />
              <JoinHelp />
            </div>
            <CampaignList memberships={memberships} />
          </>
        ) : (
          <>
            <PageHeader
              title={`Welcome, ${firstName}`}
              description="Open a campaign to go to its project room. To join another team, enter its join code below."
              className="mb-0"
            />
            <CampaignList memberships={memberships} />
            <div>
              <JoinCard me={me} title="Join a team" />
              <JoinHelp />
            </div>
          </>
        )}
      </div>
    </>
  );
}

function CampaignList({ memberships }: { memberships: Membership[] }) {
  return (
    <Card>
      <CardHeader icon={<IconTile><Briefcase /></IconTile>} title="My campaigns" description="Each campaign you take part in." />
      <ul className="divide-y divide-line">
        {memberships.map((m) => (
          <li key={m.campaign_id}>
            <Link
              href={`/student/c/${m.campaign_id}/room`}
              className="group flex items-center gap-3 px-4 py-3 no-underline hover:bg-surface-2 hover:no-underline sm:px-5"
            >
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[14px] font-semibold text-fg">{m.title}</span>
                <span className="block truncate text-[12.5px] text-fg-muted">{m.team_name ? `Your team: ${m.team_name}` : "You are not in a team here."}</span>
              </span>
              <StatusBadge status={m.status} />
              <ChevronRight className="size-4 shrink-0 text-fg-subtle group-hover:text-fg-muted" aria-hidden />
            </Link>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function JoinCard({ me, title, autoFocus }: { me: Me; title: string; autoFocus?: boolean }) {
  const router = useRouter();
  const qc = useQueryClient();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);

  const join = useMutation({
    mutationFn: () => api.post<JoinOut>("/auth/join", { join_code: code.trim().toUpperCase() }),
    onSuccess: async (r) => {
      toast.success(`You joined ${r.team_name}.`);
      await qc.invalidateQueries({ queryKey: ME_KEY });
      router.replace(`/student/c/${r.campaign_id}/room`);
    },
    onError: (err) => setError(err instanceof ApiError || err instanceof Error ? err.message : "Could not join the team."),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (code.trim().length < 3) {
      setError("Enter the join code your team leader shared.");
      return;
    }
    setError(null);
    join.mutate();
  };

  return (
    <Card>
      <CardHeader
        icon={<IconTile tone="primary"><Users /></IconTile>}
        title={title}
        description="Your lecturer or team leader gives you a code that looks like PF-7K2M9Q4X."
      />
      <form onSubmit={submit} noValidate>
        <CardBody className="space-y-4">
          {!me.user.email_verified && (
            <Notice tone="warning" title="Confirm your email first.">
              You can only join a team after your university email is confirmed. Open the link we emailed you.
            </Notice>
          )}
          <Field label="Join code" htmlFor="join-code" error={error}>
            <Input
              id="join-code"
              value={code}
              autoFocus={autoFocus}
              autoComplete="off"
              autoCapitalize="characters"
              spellCheck={false}
              placeholder="PF-XXXXXXXX"
              invalid={!!error}
              className="font-mono uppercase tracking-wide"
              onChange={(e) => {
                setCode(e.target.value);
                setError(null);
              }}
            />
          </Field>
          <Button type="submit" loading={join.isPending} icon={<ArrowRight />} className="flex-row-reverse">
            Join team
          </Button>
        </CardBody>
      </form>
    </Card>
  );
}

function JoinHelp() {
  return <p className="mt-4 text-[13px] text-fg-muted">No code yet? Ask your lecturer to add you to a team, or ask a teammate to share theirs.</p>;
}
