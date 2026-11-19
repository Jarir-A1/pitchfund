"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Users } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";
import { Crumbs } from "@/components/shell/crumbs";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader, IconTile } from "@/components/ui/card";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { Field, Input } from "@/components/ui/field";
import { PageHeader } from "@/components/ui/page";
import { api, ApiError } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { ME_KEY, useMe } from "@/lib/auth";

type JoinOut = components["schemas"]["JoinTeamOut"];

export default function StudentHomePage() {
  const router = useRouter();
  const qc = useQueryClient();
  const { data: me } = useMe();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);

  const first = me?.memberships.find((m) => m.status !== "archived") ?? me?.memberships[0];
  useEffect(() => {
    if (first) router.replace(`/student/c/${first.campaign_id}/room`);
  }, [first, router]);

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

  if (!me || first) {
    return (
      <div className="mx-auto max-w-[520px] space-y-4 pt-10">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-40" />
      </div>
    );
  }

  return (
    <>
      <Crumbs items={[{ label: "Join your team" }]} />
      <div className="mx-auto max-w-[560px]">
        <PageHeader title={`Welcome, ${me.user.full_name.split(" ")[0]}`} description="You are not in a team yet. Join one to see your pitch room." />
        <Card>
          <CardHeader
            icon={<IconTile tone="primary"><Users /></IconTile>}
            title="Join your team"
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
                  autoFocus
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
        <p className="mt-4 text-[13px] text-fg-muted">
          No code yet? Ask your lecturer to add you to a team, or ask a teammate to share theirs.
        </p>
      </div>
    </>
  );
}
