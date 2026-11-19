"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleCheck } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef } from "react";
import { AuthLayout } from "@/components/account/auth-layout";
import { Button } from "@/components/ui/button";
import { Notice, Spinner } from "@/components/ui/feedback";
import { api } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { homeFor, ME_KEY, useMe } from "@/lib/auth";

type VerifyOut = components["schemas"]["VerifyEmailOut"];

export default function VerifyEmailPage() {
  const { token } = useParams<{ token: string }>();
  const qc = useQueryClient();
  const { data: me } = useMe();
  const started = useRef(false);

  const verify = useMutation({
    mutationFn: () => api.post<VerifyOut>("/auth/verify-email", { token }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ME_KEY }),
  });

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    verify.mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <AuthLayout title="Confirm your email">
      <div aria-live="polite">
        {verify.isPending || verify.isIdle ? (
          <div className="flex items-center gap-3 text-[14px] text-fg-muted">
            <Spinner /> Checking your link.
          </div>
        ) : verify.isError ? (
          <div className="space-y-4">
            <Notice tone="danger" title="This link did not work.">
              {verify.error instanceof Error ? verify.error.message : "The link may have expired or been used already."}
            </Notice>
            <p className="text-[13.5px] text-fg-muted">
              Sign in and ask for a new link, or create the account again if you have not signed in before.
            </p>
            <Button asChild block>
              <Link href="/login">Go to sign in</Link>
            </Button>
          </div>
        ) : (
          <div className="space-y-4">
            <Notice tone="success" icon={CircleCheck} title={verify.data?.already_verified ? "Already confirmed." : "Email confirmed."}>
              {verify.data?.email} is verified. You can now join your team with its code.
            </Notice>
            <Button asChild size="lg" block>
              <Link href={me ? homeFor(me) : "/login"}>{me ? "Continue to PitchFund" : "Sign in"}</Link>
            </Button>
          </div>
        )}
      </div>
    </AuthLayout>
  );
}
