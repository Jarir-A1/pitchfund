"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";
import { AuthLayout } from "@/components/account/auth-layout";
import { PASSWORD_HINT, PasswordInput, passwordProblem } from "@/components/account/password-input";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/feedback";
import { Field } from "@/components/ui/field";
import { api, ApiError } from "@/lib/api";
import { homeFor, loadSignedInUser } from "@/lib/auth";

type Errors = { password?: string; confirm?: string; form?: string };

export default function ResetPasswordPage() {
  const { token } = useParams<{ token: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [linkBroken, setLinkBroken] = useState(false);

  const reset = useMutation({
    mutationFn: () => api.post("/auth/reset-password", { token, password }),
    onSuccess: async () => {
      toast.success("Password changed. You are signed in.");
      const fresh = await loadSignedInUser(qc);
      router.replace(homeFor(fresh));
    },
    onError: (err) => {
      if (err instanceof ApiError && err.field === "password") setErrors({ password: err.message });
      else if (err instanceof ApiError && err.field === null && err.status < 500 && /link|token|expired/i.test(err.message)) setLinkBroken(true);
      else setErrors({ form: err instanceof Error ? err.message : "Could not change the password." });
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const next: Errors = {};
    const problem = passwordProblem(password);
    if (problem) next.password = problem;
    if (confirm !== password) next.confirm = "The two passwords do not match.";
    setErrors(next);
    if (Object.keys(next).length === 0) reset.mutate();
  };

  if (linkBroken) {
    return (
      <AuthLayout title="This link has expired">
        <div className="space-y-4">
          <Notice tone="warning">Reset links work once and expire after a short time. Ask for a new one.</Notice>
          <Button asChild size="lg" block>
            <Link href="/forgot-password">Send a new link</Link>
          </Button>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      title="Choose a new password"
      subtitle="You will be signed out of other devices."
      footer={<Link href="/login">Back to sign in</Link>}
    >
      <form onSubmit={submit} noValidate className="space-y-4">
        {errors.form && <Notice tone="danger">{errors.form}</Notice>}
        <Field label="New password" htmlFor="password" error={errors.password} hint={PASSWORD_HINT}>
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
        <Field label="Repeat the new password" htmlFor="confirm" error={errors.confirm}>
          <PasswordInput
            id="confirm"
            autoComplete="new-password"
            value={confirm}
            invalid={!!errors.confirm}
            onChange={(e) => {
              setConfirm(e.target.value);
              setErrors((x) => ({ ...x, confirm: undefined }));
            }}
          />
        </Field>
        <Button type="submit" size="lg" block loading={reset.isPending}>
          {reset.isPending ? "Saving" : "Save password"}
        </Button>
      </form>
    </AuthLayout>
  );
}
