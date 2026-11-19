"use client";

import { useMutation } from "@tanstack/react-query";
import { Mail, MailCheck, User } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { AuthLayout } from "@/components/account/auth-layout";
import { DevLink } from "@/components/account/dev-link";
import { PASSWORD_HINT, PasswordInput, passwordProblem } from "@/components/account/password-input";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import { Notice } from "@/components/ui/feedback";
import { api, ApiError } from "@/lib/api";
import type { components } from "@/lib/api-types";

type SignupOut = components["schemas"]["SignupOut"];
type Errors = { full_name?: string; email?: string; password?: string; form?: string };

export default function SignupPage() {
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Errors>({});

  const signup = useMutation({
    mutationFn: () => api.post<SignupOut>("/auth/signup", { full_name: fullName.trim(), email: email.trim(), password }),
    onError: (err) => {
      if (err instanceof ApiError && (err.field === "full_name" || err.field === "email" || err.field === "password")) {
        setErrors({ [err.field]: err.message });
      } else {
        setErrors({ form: err instanceof Error ? err.message : "Could not create the account." });
      }
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const next: Errors = {};
    if (!fullName.trim()) next.full_name = "Enter your full name.";
    if (!email.trim()) next.email = "Enter your university email.";
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) next.email = "That is not a valid email address.";
    const pw = passwordProblem(password);
    if (pw) next.password = pw;
    setErrors(next);
    if (Object.keys(next).length === 0) signup.mutate();
  };

  if (signup.data) {
    return (
      <AuthLayout title="Check your email" subtitle={`We sent a link to ${signup.data.email}.`}>
        <div className="space-y-4">
          <div className="flex items-start gap-3 rounded-[var(--r-lg)] border border-line bg-surface-2 p-4 text-[13.5px] text-fg-muted">
            <MailCheck className="mt-0.5 size-4 shrink-0 text-success" aria-hidden />
            <p>{signup.data.message} Open the link to confirm your address. Then you can join your team.</p>
          </div>
          {signup.data.dev_link && <DevLink link={signup.data.dev_link} />}
          <Button asChild variant="secondary" block>
            <Link href="/login">Back to sign in</Link>
          </Button>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      title="Create your account"
      subtitle="For students. Use your university email."
      footer={
        <>
          Already have an account? <Link href="/login">Sign in</Link>
        </>
      }
    >
      <form onSubmit={submit} noValidate className="space-y-4">
        {errors.form && <Notice tone="danger">{errors.form}</Notice>}
        <Field label="Full name" htmlFor="full_name" error={errors.full_name}>
          <Input
            id="full_name"
            autoComplete="name"
            autoFocus
            value={fullName}
            invalid={!!errors.full_name}
            leading={<User />}
            placeholder="As it appears on your student card"
            onChange={(e) => {
              setFullName(e.target.value);
              setErrors((x) => ({ ...x, full_name: undefined, form: undefined }));
            }}
          />
        </Field>
        <Field label="University email" htmlFor="email" error={errors.email}>
          <Input
            id="email"
            type="email"
            inputMode="email"
            autoComplete="email"
            value={email}
            invalid={!!errors.email}
            leading={<Mail />}
            placeholder="you@mail.apu.edu.my"
            onChange={(e) => {
              setEmail(e.target.value);
              setErrors((x) => ({ ...x, email: undefined, form: undefined }));
            }}
          />
        </Field>
        <Field label="Password" htmlFor="password" error={errors.password} hint={PASSWORD_HINT}>
          <PasswordInput
            id="password"
            autoComplete="new-password"
            value={password}
            invalid={!!errors.password}
            onChange={(e) => {
              setPassword(e.target.value);
              setErrors((x) => ({ ...x, password: undefined, form: undefined }));
            }}
          />
        </Field>
        <Button type="submit" size="lg" block loading={signup.isPending}>
          {signup.isPending ? "Creating account" : "Create account"}
        </Button>
        <p className="text-[12.5px] text-fg-subtle">
          Lecturers and investors do not sign up here. They receive an invitation by email.
        </p>
      </form>
    </AuthLayout>
  );
}
