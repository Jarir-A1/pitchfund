"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Eye, EyeOff, KeyRound, Mail, Scale, ShieldCheck, ListChecks } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState, type FormEvent } from "react";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/feedback";
import { Checkbox, Field, Input, Kbd } from "@/components/ui/field";
import { Avatar } from "@/components/ui/identity";
import { api, ApiError } from "@/lib/api";
import { homeFor, loadSignedInUser, useMe } from "@/lib/auth";
import { money } from "@/lib/format";

type DemoAccounts = {
  accounts: { demo_key: string; full_name: string; email: string; role: string; role_label: string; blurb: string }[];
  demo_password: string;
  showcase: { campaign_title: string; status: string; teams: number; invested: number | null } | null;
};

const REMEMBER_KEY = "pitchfund.lastEmail";

const PRINCIPLES = [
  {
    icon: ListChecks,
    title: "A Coach that only hints",
    text: "Reads the draft against the rubric and names what is missing. It never writes the work.",
  },
  {
    icon: Scale,
    title: "A Judge that shows its evidence",
    text: "Every score quotes the rubric line and the passage in the team's own proposal, checked word for word.",
  },
  {
    icon: ShieldCheck,
    title: "A lecturer confirms the result",
    text: "The AI ranking is a proposal. Nothing is published until a person agrees with it.",
  },
];

export default function LoginPage() {
  return (
    <Suspense>
      <LoginScreen />
    </Suspense>
  );
}

function LoginScreen() {
  const router = useRouter();
  const params = useSearchParams();
  const qc = useQueryClient();
  const { data: me } = useMe();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [remember, setRemember] = useState(true);
  const [showPassword, setShowPassword] = useState(false);
  const [errors, setErrors] = useState<{ email?: string; password?: string; form?: string }>({});
  const passwordRef = useRef<HTMLInputElement>(null);

  const demo = useQuery<DemoAccounts | null>({
    queryKey: ["demo-accounts"],
    queryFn: () => api.get<DemoAccounts>("/demo/accounts").catch(() => null),
    staleTime: 300_000,
  });

  useEffect(() => {
    try {
      const saved = localStorage.getItem(REMEMBER_KEY);
      if (saved) {
        // eslint-disable-next-line react-hooks/set-state-in-effect -- syncing with browser storage / navigation after mount (not available during server rendering)
        setEmail(saved);
        passwordRef.current?.focus();
      }
    } catch {
      /* storage unavailable */
    }
  }, []);

  // Already signed in: go home.
  useEffect(() => {
    if (me) router.replace(params.get("next") || homeFor(me));
  }, [me, params, router]);

  const afterSignIn = async () => {
    const fresh = await loadSignedInUser(qc);
    const next = params.get("next");
    router.replace(next && next.startsWith("/") ? next : homeFor(fresh));
  };

  const login = useMutation({
    mutationFn: () => api.post("/auth/login", { email: email.trim(), password, remember }),
    onSuccess: async () => {
      try {
        if (remember) localStorage.setItem(REMEMBER_KEY, email.trim());
        else localStorage.removeItem(REMEMBER_KEY);
      } catch {
        /* ignore */
      }
      await afterSignIn();
    },
    onError: (err) => {
      if (err instanceof ApiError && (err.field === "email" || err.field === "password")) {
        setErrors({ [err.field]: err.message });
      } else {
        setErrors({ form: err instanceof Error ? err.message : "Sign in failed." });
      }
    },
  });

  const demoLogin = useMutation({
    mutationFn: (demo_key: string) => api.post("/demo/login", { demo_key }),
    onSuccess: afterSignIn,
    onError: (err) => setErrors({ form: err instanceof Error ? err.message : "Sign in failed." }),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const next: typeof errors = {};
    if (!email.trim()) next.email = "Enter your university email.";
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) next.email = "That is not a valid email address.";
    if (!password) next.password = "Enter your password.";
    setErrors(next);
    if (Object.keys(next).length === 0) login.mutate();
  };

  const showcase = demo.data?.showcase;

  return (
    <div className="grid min-h-dvh lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      {/* Brand panel */}
      <section className="relative hidden flex-col justify-between overflow-hidden bg-[#162b47] px-12 py-10 text-white lg:flex">
        <div className="flex items-center gap-2.5">
          <span className="inline-flex size-8 items-center justify-center rounded-[var(--r)] bg-white text-[13px] font-bold text-[#162b47]">PF</span>
          <span className="text-[16px] font-semibold tracking-tight">PitchFund</span>
        </div>

        <div className="max-w-[520px]">
          <p className="mb-3 text-[12px] font-semibold uppercase tracking-[0.12em] text-white/55">School of Business and Accounting</p>
          <h1 className="text-[34px] font-semibold leading-[1.15] tracking-tight text-white">
            The pitch assignment, run as a live funding round.
          </h1>
          <p className="mt-4 text-[15px] leading-relaxed text-white/75">
            Teams pitch to classmates and invited alumni, who back ideas with virtual dollars. An AI Judge scores each
            proposal against the rubric with quoted evidence, and the lecturer confirms the awards.
          </p>
          <ul className="mt-9 space-y-5">
            {PRINCIPLES.map((p) => (
              <li key={p.title} className="flex gap-3.5">
                <span className="mt-0.5 inline-flex size-8 shrink-0 items-center justify-center rounded-[var(--r)] border border-white/15 bg-white/5">
                  <p.icon className="size-4 text-white/85" aria-hidden />
                </span>
                <span>
                  <span className="block text-[14.5px] font-semibold text-white">{p.title}</span>
                  <span className="block text-[13.5px] leading-relaxed text-white/65">{p.text}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>

        <div className="flex items-end justify-between gap-6 border-t border-white/10 pt-5 text-[12.5px] text-white/60">
          {showcase ? (
            <div className="flex gap-8">
              <div>
                <div className="text-white/45">Open campaign</div>
                <div className="mt-0.5 font-semibold text-white">{showcase.campaign_title}</div>
              </div>
              <div>
                <div className="text-white/45">Teams</div>
                <div className="num mt-0.5 font-semibold text-white">{showcase.teams}</div>
              </div>
              {showcase.invested !== null && (
                <div>
                  <div className="text-white/45">Invested</div>
                  <div className="num mt-0.5 font-semibold text-white">{money(showcase.invested)}</div>
                </div>
              )}
            </div>
          ) : (
            <span>Asia Pacific University · Final Year Project</span>
          )}
          <span className="hidden xl:block">Virtual dollars only. No real money.</span>
        </div>
      </section>

      {/* Form */}
      <section className="flex items-center justify-center px-5 py-10 sm:px-10">
        <div className="w-full max-w-[400px]">
          <div className="mb-8 flex items-center gap-2.5 lg:hidden">
            <span className="inline-flex size-8 items-center justify-center rounded-[var(--r)] bg-primary text-[13px] font-bold text-on-fill">PF</span>
            <span className="text-[16px] font-semibold">PitchFund</span>
          </div>
          <h2 className="text-[24px] font-semibold tracking-tight">Sign in</h2>
          <p className="mt-1 text-[14px] text-fg-muted">Use your university account.</p>

          <form onSubmit={submit} noValidate className="mt-7 space-y-4">
            {errors.form && <Notice tone="danger">{errors.form}</Notice>}
            <Field label="University email" htmlFor="email" error={errors.email}>
              <Input
                id="email"
                type="email"
                inputMode="email"
                autoComplete="username"
                placeholder="you@mail.apu.edu.my"
                value={email}
                invalid={!!errors.email}
                leading={<Mail />}
                onChange={(e) => {
                  setEmail(e.target.value);
                  setErrors((x) => ({ ...x, email: undefined, form: undefined }));
                }}
                autoFocus
              />
            </Field>
            <Field
              label="Password"
              htmlFor="password"
              error={errors.password}
              aside={
                <Link href="/forgot-password" className="text-[12.5px]">
                  Forgot password?
                </Link>
              }
            >
              <Input
                id="password"
                ref={passwordRef}
                type={showPassword ? "text" : "password"}
                autoComplete="current-password"
                placeholder="Your password"
                value={password}
                invalid={!!errors.password}
                leading={<KeyRound />}
                onChange={(e) => {
                  setPassword(e.target.value);
                  setErrors((x) => ({ ...x, password: undefined, form: undefined }));
                }}
                trailing={
                  <button
                    type="button"
                    onClick={() => setShowPassword((v) => !v)}
                    className="inline-flex size-8 items-center justify-center rounded-[var(--r)] text-fg-subtle hover:text-fg"
                    aria-label={showPassword ? "Hide password" : "Show password"}
                  >
                    {showPassword ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
                  </button>
                }
              />
            </Field>
            <Checkbox checked={remember} onCheckedChange={setRemember} label="Keep me signed in on this device" />
            <Button type="submit" size="lg" block loading={login.isPending} icon={<ArrowRight />} className="flex-row-reverse">
              {login.isPending ? "Signing in" : "Sign in"}
            </Button>
          </form>

          <p className="mt-5 text-center text-[13.5px] text-fg-muted">
            Student without an account? <Link href="/signup">Create one with your university email</Link>
          </p>

          {demo.data && demo.data.accounts.length > 0 && (
            <div className="mt-8">
              <div className="mb-3 flex items-center gap-3 text-[12px] font-medium uppercase tracking-[0.08em] text-fg-subtle">
                <span className="h-px flex-1 bg-line" />
                Demo accounts
                <span className="h-px flex-1 bg-line" />
              </div>
              <ul className="space-y-2">
                {demo.data.accounts.map((a) => (
                  <li key={a.demo_key}>
                    <button
                      type="button"
                      disabled={demoLogin.isPending}
                      onClick={() => demoLogin.mutate(a.demo_key)}
                      className="group flex w-full items-center gap-3 rounded-[var(--r-lg)] border border-line bg-surface px-3 py-2.5 text-left shadow-1 transition-colors hover:border-line-strong hover:bg-surface-2 disabled:opacity-60"
                    >
                      <Avatar name={a.full_name} size="sm" />
                      <span className="min-w-0 flex-1">
                        <span className="flex items-center gap-2">
                          <span className="truncate text-[13.5px] font-semibold">{a.full_name}</span>
                          <Badge tone="outline">{a.role_label}</Badge>
                        </span>
                        <span className="block truncate text-[12.5px] text-fg-muted">{a.blurb}</span>
                      </span>
                      <ArrowRight className="size-4 text-fg-subtle transition-transform group-hover:translate-x-0.5" aria-hidden />
                    </button>
                  </li>
                ))}
              </ul>
              <p className="mt-3 text-[12.5px] text-fg-subtle">
                Demo mode. Each account also signs in on the form with the password <Kbd>{demo.data.demo_password}</Kbd>.
                {showcase && (
                  <span className="ml-1 inline-flex align-middle">
                    <StatusBadge status={showcase.status} />
                  </span>
                )}
              </p>
            </div>
          )}

          <p className="mt-10 text-center text-[12px] text-fg-subtle">PitchFund · Asia Pacific University · Final Year Project</p>
        </div>
      </section>
    </div>
  );
}
