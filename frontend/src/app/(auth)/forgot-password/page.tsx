"use client";

import { useMutation } from "@tanstack/react-query";
import { ArrowLeft, Mail, MailCheck } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { AuthLayout } from "@/components/account/auth-layout";
import { DevLink } from "@/components/account/dev-link";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/feedback";
import { Field, Input } from "@/components/ui/field";
import { api } from "@/lib/api";
import type { components } from "@/lib/api-types";

type MessageOut = components["schemas"]["MessageOut"];

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);

  const send = useMutation({
    mutationFn: () => api.post<MessageOut>("/auth/forgot-password", { email: email.trim() }),
    onError: (err) => setError(err instanceof Error ? err.message : "Could not send the link."),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) {
      setError("Enter the email address of your account.");
      return;
    }
    setError(null);
    send.mutate();
  };

  const back = (
    <Link href="/login" className="inline-flex items-center gap-1.5">
      <ArrowLeft className="size-3.5" aria-hidden /> Back to sign in
    </Link>
  );

  if (send.data) {
    return (
      <AuthLayout title="Check your email" footer={back}>
        <div className="space-y-4">
          <div className="flex items-start gap-3 rounded-[var(--r-lg)] border border-line bg-surface-2 p-4 text-[13.5px] text-fg-muted">
            <MailCheck className="mt-0.5 size-4 shrink-0 text-success" aria-hidden />
            <p>{send.data.message}</p>
          </div>
          {send.data.dev_link && <DevLink link={send.data.dev_link} />}
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title="Reset your password" subtitle="Enter your email. We will send you a link to choose a new password." footer={back}>
      <form onSubmit={submit} noValidate className="space-y-4">
        {error && <Notice tone="danger">{error}</Notice>}
        <Field label="Email" htmlFor="email">
          <Input
            id="email"
            type="email"
            inputMode="email"
            autoComplete="email"
            autoFocus
            value={email}
            leading={<Mail />}
            placeholder="you@mail.apu.edu.my"
            onChange={(e) => {
              setEmail(e.target.value);
              setError(null);
            }}
          />
        </Field>
        <Button type="submit" size="lg" block loading={send.isPending}>
          {send.isPending ? "Sending" : "Send reset link"}
        </Button>
      </form>
    </AuthLayout>
  );
}
