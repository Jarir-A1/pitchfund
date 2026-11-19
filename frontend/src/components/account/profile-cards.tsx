"use client";

import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeftRight, Check, FileText, KeyRound, LogOut, Pencil, ShieldCheck, Trash2, Wallet } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";
import { PASSWORD_HINT, PasswordInput, passwordProblem } from "@/components/account/password-input";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardFooter, CardHeader, IconTile } from "@/components/ui/card";
import { Meter } from "@/components/ui/data";
import { Dialog, useConfirm } from "@/components/ui/dialog";
import { Checkbox, Field, Input, Select } from "@/components/ui/field";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { Avatar } from "@/components/ui/identity";
import { StatusBadge } from "@/components/ui/badge";
import { api, ApiError, errorMessage } from "@/lib/api";
import { homeFor, loadSignedInUser, ME_KEY, useSignOut, type Me, type Membership } from "@/lib/auth";
import { date, money, num } from "@/lib/format";
import { accountApi, accountKeys, type Demographics, type Profile } from "@/lib/queries/account";

/* ------------------------------------------------------------------ rename */
/** Mount only while open, so the fields start fresh each time. */
export function EditNameDialog({ onClose, current }: { onClose: () => void; current: string }) {
  const onOpenChange = (o: boolean) => !o && onClose();
  const open = true;
  const qc = useQueryClient();
  const [name, setName] = useState(current);
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => api.patch("/me/profile", { full_name: name.trim() }),
    onSuccess: () => {
      toast.success("Name updated.");
      qc.invalidateQueries({ queryKey: accountKeys.profile });
      qc.invalidateQueries({ queryKey: ME_KEY });
      onOpenChange(false);
    },
    onError: (e) => setError(errorMessage(e)),
  });

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Change your name"
      size="sm"
      onSubmit={() => (name.trim() ? save.mutate() : setError("Enter your full name."))}
      footer={
        <>
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" loading={save.isPending}>
            Save
          </Button>
        </>
      }
    >
      <Field label="Full name" htmlFor="profile-name" error={error}>
        <Input id="profile-name" value={name} autoFocus invalid={!!error} onChange={(e) => setName(e.target.value)} />
      </Field>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ password */
/** Mount only while open, so the fields start empty each time. */
export function ChangePasswordDialog({ onClose }: { onClose: () => void }) {
  const onOpenChange = (o: boolean) => !o && onClose();
  const open = true;
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [errors, setErrors] = useState<{ current?: string; next?: string; again?: string; form?: string }>({});

  const change = useMutation({
    mutationFn: () => api.post<{ message: string }>("/me/password", { current_password: current, new_password: next }),
    onSuccess: (r) => {
      toast.success(r.message);
      onOpenChange(false);
    },
    onError: (err) => {
      if (err instanceof ApiError && err.field === "current_password") setErrors({ current: err.message });
      else if (err instanceof ApiError && err.field === "new_password") setErrors({ next: err.message });
      else setErrors({ form: errorMessage(err) });
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const found: typeof errors = {};
    if (!current) found.current = "Enter your current password.";
    const p = passwordProblem(next);
    if (p) found.next = p;
    if (again !== next) found.again = "The two passwords do not match.";
    setErrors(found);
    if (Object.keys(found).length === 0) change.mutate();
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Change password"
      description="Other devices are signed out. This one stays signed in."
      size="sm"
      onSubmit={submit}
      footer={
        <>
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button type="submit" loading={change.isPending}>
            Change password
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {errors.form && <Notice tone="danger">{errors.form}</Notice>}
        <Field label="Current password" htmlFor="pw-current" error={errors.current}>
          <PasswordInput id="pw-current" autoComplete="current-password" autoFocus value={current} invalid={!!errors.current} onChange={(e) => setCurrent(e.target.value)} />
        </Field>
        <Field label="New password" htmlFor="pw-new" error={errors.next} hint={PASSWORD_HINT}>
          <PasswordInput id="pw-new" autoComplete="new-password" value={next} invalid={!!errors.next} onChange={(e) => setNext(e.target.value)} />
        </Field>
        <Field label="Repeat the new password" htmlFor="pw-again" error={errors.again}>
          <PasswordInput id="pw-again" autoComplete="new-password" value={again} invalid={!!errors.again} onChange={(e) => setAgain(e.target.value)} />
        </Field>
      </div>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ wallets */
export function WalletsCard({ memberships }: { memberships: Membership[] }) {
  const wallets = useQueries({
    queries: memberships.map((m) => ({
      queryKey: ["wallet", m.campaign_id],
      queryFn: () => accountApi.wallet(m.campaign_id),
      retry: false,
    })),
  });
  return (
    <Card>
      <CardHeader icon={<IconTile tone="funding"><Wallet /></IconTile>} title="My wallets" description="One wallet for each campaign you take part in." />
      <div className="divide-y divide-line">
        {memberships.map((m, i) => {
          const q = wallets[i];
          const w = q.data;
          return (
            <div key={m.campaign_id} className="px-4 py-4 sm:px-5">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="truncate text-[14px] font-semibold">{m.title}</div>
                  {m.team_name && <div className="text-[12.5px] text-fg-muted">Team {m.team_name}</div>}
                </div>
                <StatusBadge status={m.status} />
              </div>
              {q.isPending ? (
                <Skeleton className="h-14" />
              ) : q.isError || !w ? (
                <p className="text-[13px] text-fg-muted">No wallet for this campaign yet.</p>
              ) : (
                <div className="space-y-3">
                  <dl className="grid grid-cols-3 gap-3">
                    <div>
                      <dt className="text-[12px] uppercase tracking-[0.04em] text-fg-subtle">Balance</dt>
                      <dd className="num mt-0.5 text-[18px] font-semibold text-funding">{money(w.balance)}</dd>
                    </div>
                    <div>
                      <dt className="text-[12px] uppercase tracking-[0.04em] text-fg-subtle">Invested</dt>
                      <dd className="num mt-0.5 text-[18px] font-semibold">{money(w.invested)}</dd>
                    </div>
                    <div>
                      <dt className="text-[12px] uppercase tracking-[0.04em] text-fg-subtle">Opening</dt>
                      <dd className="num mt-0.5 text-[18px] font-semibold text-fg-muted">{money(w.opening)}</dd>
                    </div>
                  </dl>
                  <Meter
                    value={w.distinct_teams}
                    max={Math.max(w.min_required, 1)}
                    tone={w.complete ? "funding" : "primary"}
                    size="sm"
                    label="Teams backed"
                    showValue={
                      <>
                        <span>
                          Backed <span className="num">{num(w.distinct_teams)}</span> of at least <span className="num">{num(w.min_required)}</span> teams
                        </span>
                        <span>{w.complete ? "Complete" : `${num(w.remaining_to_complete)} to go`}</span>
                      </>
                    }
                  />
                  <Button asChild size="sm" variant="secondary">
                    <Link href={m.role === "investor" ? `/investor/c/${m.campaign_id}/portfolio` : `/student/c/${m.campaign_id}/wallet`}>
                      {m.role === "investor" ? "Open portfolio" : "Open wallet"}
                    </Link>
                  </Button>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ fairness declaration (NFR6) */
const LANGUAGE_LABEL: Record<string, string> = {
  english_first: "English is my first language",
  english_additional: "English is an additional language",
  prefer_not: "I prefer not to say",
};
const RESIDENCY_LABEL: Record<string, string> = {
  domestic: "Domestic student",
  international: "International student",
  prefer_not: "I prefer not to say",
};

export function FairnessCard() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const q = useQuery({ queryKey: accountKeys.demographics, queryFn: accountApi.demographics });
  const [langEdit, setLang] = useState<string | null>(null);
  const [resEdit, setRes] = useState<string | null>(null);
  const [consentEdit, setConsent] = useState<boolean | null>(null);
  const [editing, setEditing] = useState(false);

  const d = q.data;
  const lang = langEdit ?? d?.language_background ?? "";
  const res = resEdit ?? d?.residency ?? "";
  const consent = consentEdit ?? !!d?.declared;

  const store = (data: Demographics) => qc.setQueryData(accountKeys.demographics, data);

  const save = useMutation({
    mutationFn: () => api.put<Demographics>("/me/demographics", { language_background: lang, residency: res, consent }),
    onSuccess: (data) => {
      store(data);
      setLang(null);
      setRes(null);
      setConsent(null);
      setEditing(false);
      toast.success("Your answers are saved.");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const remove = useMutation({
    mutationFn: () => api.delete<Demographics>("/me/demographics"),
    onSuccess: (data) => {
      store(data);
      setLang(null);
      setRes(null);
      setConsent(null);
      toast.success("Your answers were deleted.");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const ask = async () => {
    const r = await confirm({
      title: "Delete your answers?",
      message: "This withdraws your consent and removes what you declared. It does not affect your marks or your team.",
      confirmLabel: "Delete my answers",
      tone: "danger",
    });
    if (r.confirmed) remove.mutate();
  };

  const showForm = !!d && (!d.declared || editing);
  const canSave = !!lang && !!res && consent;

  return (
    <Card>
      <CardHeader
        icon={<IconTile tone="ai"><ShieldCheck /></IconTile>}
        title="Fairness check (optional)"
        description="Help us test whether the AI Judge treats everyone equally."
        actions={d?.declared ? <Badge tone="success" dot>Shared</Badge> : undefined}
      />
      <CardBody className="space-y-4">
        {q.isPending ? (
          <Skeleton className="h-24" />
        ) : q.isError || !d ? (
          <Notice tone="warning">{errorMessage(q.error)}</Notice>
        ) : (
          <>
            <p className="text-[13.5px] leading-relaxed text-fg-muted">{d.purpose}</p>
            {showForm ? (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  if (canSave) save.mutate();
                }}
                className="space-y-4"
              >
                <Field label="Language background" htmlFor="fair-lang">
                  <Select id="fair-lang" value={lang} onChange={(e) => setLang(e.target.value)}>
                    <option value="">Choose one</option>
                    {d.language_options.map((o) => (
                      <option key={o} value={o}>
                        {LANGUAGE_LABEL[o] ?? o}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="Residency" htmlFor="fair-res">
                  <Select id="fair-res" value={res} onChange={(e) => setRes(e.target.value)}>
                    <option value="">Choose one</option>
                    {d.residency_options.map((o) => (
                      <option key={o} value={o}>
                        {RESIDENCY_LABEL[o] ?? o}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Checkbox
                  checked={consent}
                  onCheckedChange={setConsent}
                  label="I agree that my answers are used for this purpose only, and only as group totals."
                  description="You can delete them at any time."
                />
                <div className="flex gap-2">
                  <Button type="submit" icon={<Check />} disabled={!canSave} loading={save.isPending}>
                    Save my answers
                  </Button>
                  {d.declared && (
                    <Button type="button" variant="secondary" onClick={() => setEditing(false)}>
                      Cancel
                    </Button>
                  )}
                </div>
              </form>
            ) : (
              <dl className="grid grid-cols-[minmax(120px,40%)_1fr] gap-y-2 text-[13.5px]">
                <dt className="text-fg-muted">Language</dt>
                <dd>{LANGUAGE_LABEL[d.language_background ?? ""] ?? d.language_background}</dd>
                <dt className="text-fg-muted">Residency</dt>
                <dd>{RESIDENCY_LABEL[d.residency ?? ""] ?? d.residency}</dd>
                <dt className="text-fg-muted">Consent given</dt>
                <dd>{date(d.consented_at)}</dd>
              </dl>
            )}
          </>
        )}
      </CardBody>
      {d?.declared && !editing && (
        <CardFooter>
          <Button size="sm" variant="secondary" icon={<Pencil />} onClick={() => setEditing(true)}>
            Change
          </Button>
          <Button size="sm" variant="ghost" icon={<Trash2 />} loading={remove.isPending} onClick={ask}>
            Delete my answers
          </Button>
        </CardFooter>
      )}
    </Card>
  );
}

/* ------------------------------------------------------------------ data notices (FR33) */
export function NoticesCard({ memberships }: { memberships: Membership[] }) {
  const qc = useQueryClient();
  const notices = useQueries({
    queries: memberships.map((m) => ({
      queryKey: accountKeys.notice(m.campaign_id),
      queryFn: () => accountApi.notice(m.campaign_id),
      retry: false,
    })),
  });
  const ack = useMutation({
    mutationFn: (cid: string) => api.post(`/me/notices/${cid}/ack`),
    onSuccess: (_d, cid) => {
      toast.success("Thank you. Your acknowledgement is recorded.");
      qc.invalidateQueries({ queryKey: accountKeys.notice(cid) });
      qc.invalidateQueries({ queryKey: ME_KEY });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <Card>
      <CardHeader icon={<IconTile><FileText /></IconTile>} title="Data notices" description="How each campaign handles your work and data." />
      <div className="divide-y divide-line">
        {memberships.map((m, i) => {
          const q = notices[i];
          const n = q.data;
          return (
            <div key={m.campaign_id} className="px-4 py-4 sm:px-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-[14px] font-semibold">{m.title}</div>
                {n ? (
                  n.acknowledged ? (
                    <Badge tone="success" icon={<Check />}>Acknowledged {date(n.acknowledged_at)}</Badge>
                  ) : (
                    <Badge tone="warning" dot>Needs your acknowledgement</Badge>
                  )
                ) : null}
              </div>
              {q.isPending ? (
                <Skeleton className="mt-3 h-10" />
              ) : q.isError || !n ? (
                <p className="mt-2 text-[13px] text-fg-muted">The notice could not be loaded.</p>
              ) : (
                <>
                  <p className="mt-1 text-[12.5px] text-fg-muted">
                    Kept for <span className="num">{n.retention_days}</span> days after the campaign ends. Set by {n.lecturer_name}.
                  </p>
                  <details className="group mt-2">
                    <summary className="cursor-pointer text-[13px] font-medium text-link">Read the notice</summary>
                    <p className="mt-2 whitespace-pre-line rounded-[var(--r)] border border-line bg-surface-2 p-3 text-[13px] leading-relaxed">{n.text}</p>
                  </details>
                  {n.can_acknowledge && (
                    <Button size="sm" className="mt-3" icon={<Check />} loading={ack.isPending && ack.variables === m.campaign_id} onClick={() => ack.mutate(m.campaign_id)}>
                      I have read this
                    </Button>
                  )}
                </>
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------ session */
type DemoAccounts = { accounts: { demo_key: string; full_name: string; email: string; role: string; role_label: string }[] };

export function SessionCard({ me, profile, onChangePassword }: { me: Me; profile?: Profile; onChangePassword: () => void }) {
  const qc = useQueryClient();
  const router = useRouter();
  const signOut = useSignOut();
  const confirm = useConfirm();
  const [leaving, setLeaving] = useState(false);

  const demo = useQuery({
    queryKey: ["demo-accounts"],
    queryFn: () => api.get<DemoAccounts>("/demo/accounts"),
    enabled: me.demo_mode,
    staleTime: 300_000,
    retry: false,
  });

  const switchTo = useMutation({
    mutationFn: (key: string) => api.post("/demo/switch", { demo_key: key }),
    onSuccess: async () => {
      const fresh = await loadSignedInUser(qc);
      toast.success(`Now signed in as ${fresh?.user.full_name ?? "another account"}.`);
      router.replace(homeFor(fresh));
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const revoke = useMutation({
    mutationFn: () => api.post<{ message: string }>("/me/sessions/revoke-others"),
    onSuccess: (r) => toast.success(r.message),
    onError: (e) => toast.error(errorMessage(e)),
  });

  const resend = useMutation({
    mutationFn: () => api.post<{ message: string; dev_link?: string | null }>("/auth/verify-email/resend"),
    onSuccess: (r) => toast.success(r.message, r.dev_link ? { description: r.dev_link, duration: 15000 } : undefined),
    onError: (e) => toast.error(errorMessage(e)),
  });

  const out = async () => {
    const r = await confirm({ title: "Sign out?", message: "You will need to sign in again to continue.", confirmLabel: "Sign out" });
    if (!r.confirmed) return;
    setLeaving(true);
    await signOut();
  };

  return (
    <>
      <Card>
        <CardHeader icon={<IconTile><KeyRound /></IconTile>} title="Security" />
        <CardBody className="space-y-3">
          {!me.user.email_verified && (
            <Notice tone="warning" title="Your email is not confirmed yet.">
              <Button size="sm" variant="secondary" className="mt-2" loading={resend.isPending} onClick={() => resend.mutate()}>
                Send a new link
              </Button>
            </Notice>
          )}
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" size="sm" icon={<KeyRound />} onClick={onChangePassword}>
              Change password
            </Button>
            <Button variant="secondary" size="sm" loading={revoke.isPending} onClick={() => revoke.mutate()}>
              Sign out other devices
            </Button>
          </div>
          {profile?.last_login_at && <p className="text-[12.5px] text-fg-subtle">Last sign-in {date(profile.last_login_at)}.</p>}
        </CardBody>
      </Card>

      {me.demo_mode && (
        <Card>
          <CardHeader icon={<IconTile><ArrowLeftRight /></IconTile>} title="Switch demo account" description="Try the app as another role. No password needed." />
          <CardBody className="space-y-2">
            {demo.isPending ? (
              <Skeleton className="h-24" />
            ) : demo.isError || !demo.data ? (
              <p className="text-[13px] text-fg-muted">Demo accounts are not available.</p>
            ) : (
              <ul className="space-y-1.5">
                {demo.data.accounts.map((a) => {
                  const current = a.email === me.user.email;
                  return (
                    <li key={a.demo_key}>
                      <button
                        type="button"
                        disabled={current || switchTo.isPending}
                        onClick={() => switchTo.mutate(a.demo_key)}
                        className="flex w-full items-center gap-3 rounded-[var(--r)] border border-line bg-surface px-3 py-2 text-left hover:bg-surface-2 disabled:cursor-default disabled:opacity-70 disabled:hover:bg-surface"
                      >
                        <Avatar name={a.full_name} size="sm" />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[13.5px] font-medium">{a.full_name}</span>
                          <span className="block text-[12px] text-fg-muted">{a.role_label}</span>
                        </span>
                        {current && <Badge tone="primary">You</Badge>}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </CardBody>
        </Card>
      )}

      <Card>
        <CardHeader title="Session" />
        <CardBody>
          <p className="mb-3 text-[13px] text-fg-muted">Signed in as {me.user.email}.</p>
          <Button variant="secondary" icon={<LogOut />} loading={leaving} onClick={out}>
            Sign out
          </Button>
        </CardBody>
      </Card>
    </>
  );
}
