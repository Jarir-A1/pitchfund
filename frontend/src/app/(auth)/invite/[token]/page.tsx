"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { User } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";
import { AuthLayout } from "@/components/account/auth-layout";
import { PASSWORD_HINT, PasswordInput, passwordProblem } from "@/components/account/password-input";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { KeyValue } from "@/components/ui/data";
import { api, ApiError } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { homeFor, loadSignedInUser, ROLE_LABEL } from "@/lib/auth";
import { date } from "@/lib/format";

type Invite = components["schemas"]["InviteDetailsOut"];
type Errors = { full_name?: string; password?: string; form?: string };

export default function InvitePage() {
  const { token } = useParams<{ token: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const [nameEdit, setFullName] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Errors>({});

  const invite = useQuery({
    queryKey: ["invite", token],
    queryFn: () => api.get<Invite>(`/auth/invite/${token}`),
    retry: false,
  });

  const fullName = nameEdit ?? invite.data?.full_name ?? "";

  const accept = useMutation({
    mutationFn: () => api.post(`/auth/invite/${token}/accept`, { full_name: fullName.trim() || null, password }),
    onSuccess: async () => {
      toast.success("Your account is ready.");
      const fresh = await loadSignedInUser(qc);
      router.replace(homeFor(fresh));
    },
    onError: (err) => {
      if (err instanceof ApiError && (err.field === "full_name" || err.field === "password")) setErrors({ [err.field]: err.message });
      else setErrors({ form: err instanceof Error ? err.message : "Could not accept the invitation." });
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const next: Errors = {};
    if (!fullName.trim()) next.full_name = "Enter your full name.";
    const problem = passwordProblem(password);
    if (problem) next.password = problem;
    setErrors(next);
    if (Object.keys(next).length === 0) accept.mutate();
  };

  if (invite.isPending) {
    return (
      <AuthLayout title="Your invitation">
        <div className="space-y-3">
          <Skeleton className="h-16" />
          <Skeleton className="h-9" />
          <Skeleton className="h-9" />
        </div>
      </AuthLayout>
    );
  }

  if (invite.isError || !invite.data.valid) {
    const message =
      invite.data?.message ?? (invite.error instanceof Error ? invite.error.message : "This invitation cannot be used.");
    return (
      <AuthLayout title="This invitation cannot be used">
        <div className="space-y-4">
          <Notice tone="warning">{message}</Notice>
          <p className="text-[13.5px] text-fg-muted">Ask the person who invited you to send a new invitation.</p>
          <Button asChild variant="secondary" block>
            <Link href="/login">Go to sign in</Link>
          </Button>
        </div>
      </AuthLayout>
    );
  }

  const d = invite.data;
  return (
    <AuthLayout title="Accept your invitation" subtitle="Set your name and a password to finish.">
      <form onSubmit={submit} noValidate className="space-y-4">
        <div className="rounded-[var(--r-lg)] border border-line bg-surface-2 p-4">
          <KeyValue
            dense
            items={[
              { label: "Email", value: <span className="break-all">{d.email}</span> },
              { label: "Role", value: <Badge tone="primary">{ROLE_LABEL[d.role]}</Badge> },
              ...(d.campaign_title ? [{ label: "Campaign", value: d.campaign_title }] : []),
              ...(d.team_name ? [{ label: "Team", value: d.team_name }] : []),
              ...(d.invited_by ? [{ label: "Invited by", value: d.invited_by }] : []),
              { label: "Valid until", value: date(d.expires_at) },
            ]}
          />
        </div>
        {errors.form && <Notice tone="danger">{errors.form}</Notice>}
        <Field label="Full name" htmlFor="full_name" error={errors.full_name}>
          <Input
            id="full_name"
            autoComplete="name"
            value={fullName}
            invalid={!!errors.full_name}
            leading={<User />}
            onChange={(e) => {
              setFullName(e.target.value);
              setErrors((x) => ({ ...x, full_name: undefined }));
            }}
          />
        </Field>
        <Field label="Choose a password" htmlFor="password" error={errors.password} hint={PASSWORD_HINT}>
          <PasswordInput
            id="password"
            autoComplete="new-password"
            autoFocus
            value={password}
            invalid={!!errors.password}
            onChange={(e) => {
              setPassword(e.target.value);
              setErrors((x) => ({ ...x, password: undefined, form: undefined }));
            }}
          />
        </Field>
        <Button type="submit" size="lg" block loading={accept.isPending}>
          {accept.isPending ? "Creating account" : "Create my account"}
        </Button>
      </form>
    </AuthLayout>
  );
}
