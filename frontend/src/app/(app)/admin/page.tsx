"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock, MailPlus, Search, Send, UserCheck, UserPlus, UserX } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";
import { DevLink } from "@/components/account/dev-link";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { Stat, StatRow, Table, TableWrap, Td, Th, Tr } from "@/components/ui/data";
import { Dialog, useConfirm } from "@/components/ui/dialog";
import { EmptyState, Notice, Skeleton } from "@/components/ui/feedback";
import { Field, Input, Segmented } from "@/components/ui/field";
import { Avatar } from "@/components/ui/identity";
import { PageHeader } from "@/components/ui/page";
import { Crumbs } from "@/components/shell/crumbs";
import { api, ApiError, errorMessage } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { date, num, relative } from "@/lib/format";
import { accountApi, accountKeys, type Lecturer } from "@/lib/queries/account";

type ActionOut = components["schemas"]["LecturerActionOut"];
type InviteOut = components["schemas"]["LecturerInviteOut"];
type Filter = "all" | "active" | "invited" | "deactivated";

function StatusPill({ l }: { l: Lecturer }) {
  if (l.status === "active") return <Badge tone="success" dot>Active</Badge>;
  if (l.status === "invited")
    return l.invite_expired ? (
      <Badge tone="warning" dot title="The invitation link has expired. Send a new one.">
        Invite expired
      </Badge>
    ) : (
      <Badge tone="info" dot title={l.invite_expires_at ? `Link valid until ${date(l.invite_expires_at)}` : undefined}>
        Invited
      </Badge>
    );
  return <Badge tone="neutral" dot>Deactivated</Badge>;
}

export default function AdminPage() {
  const qc = useQueryClient();
  const confirm = useConfirm();
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [addOpen, setAddOpen] = useState(false);
  const [linkFor, setLinkFor] = useState<{ email: string; link: string } | null>(null);

  useEffect(() => {
    const t = setTimeout(() => setQ(search.trim()), 250);
    return () => clearTimeout(t);
  }, [search]);

  const list = useQuery({
    queryKey: accountKeys.lecturers(filter, q),
    queryFn: () => accountApi.lecturers(filter, q),
    placeholderData: keepPreviousData,
  });
  const refresh = () => qc.invalidateQueries({ queryKey: accountKeys.lecturersAll });

  const reactivate = useMutation({
    mutationFn: (id: string) => api.post<ActionOut>(`/admin/lecturers/${id}/reactivate`),
    onSuccess: (r) => {
      toast.success(r.message || `${r.lecturer.full_name} can sign in again.`);
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const deactivate = useMutation({
    mutationFn: ({ id, reason }: { id: string; reason?: string }) =>
      api.post<ActionOut>(`/admin/lecturers/${id}/deactivate`, { reason: reason ?? null }),
    onSuccess: (r) => {
      refresh();
      toast.success(`${r.lecturer.full_name} was deactivated.`, {
        description: r.sessions_revoked ? `Signed out of ${r.sessions_revoked} session${r.sessions_revoked === 1 ? "" : "s"}.` : undefined,
        duration: 8000,
        action: { label: "Undo", onClick: () => reactivate.mutate(r.lecturer.id) },
      });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const resend = useMutation({
    mutationFn: (l: Lecturer) => api.post<ActionOut>(`/admin/lecturers/${l.id}/resend-invite`).then((r) => ({ r, l })),
    onSuccess: ({ r, l }) => {
      toast.success(r.message || `A new invitation was sent to ${l.email}.`);
      if (r.invite?.dev_link) setLinkFor({ email: l.email, link: r.invite.dev_link });
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const askDeactivate = async (l: Lecturer) => {
    const res = await confirm({
      title: `Deactivate ${l.full_name}?`,
      message: (
        <>
          They will be signed out everywhere and cannot sign in. Their {l.campaigns} campaign{l.campaigns === 1 ? "" : "s"} stay
          exactly as they are. You can reactivate the account at any time.
        </>
      ),
      confirmLabel: "Deactivate",
      tone: "danger",
      requireReason: { label: "Reason", placeholder: "For example: left the university" },
    });
    if (res.confirmed) deactivate.mutate({ id: l.id, reason: res.reason });
  };

  const totals = list.data?.totals;
  const rows = list.data?.lecturers ?? [];

  return (
    <>
      <Crumbs items={[{ label: "Lecturers" }]} />
      <PageHeader
        title="Lecturer accounts"
        description="Invite lecturers, and switch accounts off when someone leaves. Lecturers create and run their own campaigns."
        actions={
          <Button icon={<UserPlus />} onClick={() => setAddOpen(true)}>
            Add lecturer
          </Button>
        }
      />

      <Card className="mb-5">
        <CardBody>
          {totals ? (
            <StatRow>
              <Stat label="Lecturers" value={num(totals.lecturers)} />
              <Stat label="Active" value={num(totals.active)} tone="funding" />
              <Stat label="Invited" value={num(totals.invited)} />
              <Stat label="Deactivated" value={num(totals.deactivated)} />
              <Stat label="Campaigns" value={num(totals.campaigns)} />
              <Stat label="Live now" value={num(totals.live_campaigns)} tone="primary" />
            </StatRow>
          ) : (
            <Skeleton className="h-12" />
          )}
        </CardBody>
      </Card>

      <Card>
        <CardHeader
          title="Accounts"
          actions={
            <Segmented<Filter>
              label="Show accounts"
              size="sm"
              value={filter}
              onChange={setFilter}
              options={[
                { value: "all", label: "All" },
                { value: "active", label: "Active" },
                { value: "invited", label: "Invited" },
                { value: "deactivated", label: "Deactivated" },
              ]}
            />
          }
        />
        <div className="border-b border-line px-4 py-3 sm:px-5">
          <label className="sr-only" htmlFor="lecturer-search">
            Search lecturers
          </label>
          <Input
            id="lecturer-search"
            type="search"
            placeholder="Search by name or email"
            leading={<Search />}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="sm:max-w-[320px]"
          />
        </div>

        {list.isPending ? (
          <CardBody className="space-y-3">
            {[0, 1, 2, 3].map((i) => (
              <Skeleton key={i} className="h-12" />
            ))}
          </CardBody>
        ) : list.isError ? (
          <CardBody>
            <Notice tone="danger" title="Could not load the lecturer list." action={<Button size="sm" variant="secondary" onClick={() => list.refetch()}>Try again</Button>}>
              {errorMessage(list.error)}
            </Notice>
          </CardBody>
        ) : rows.length === 0 ? (
          <EmptyState
            icon={UserPlus}
            title={q || filter !== "all" ? "No lecturers match" : "No lecturers yet"}
            action={!q && filter === "all" ? <Button icon={<UserPlus />} onClick={() => setAddOpen(true)}>Add lecturer</Button> : undefined}
          >
            {q || filter !== "all" ? "Try another filter or search." : "Invite the first lecturer. They get a link to set their own password."}
          </EmptyState>
        ) : (
          <TableWrap>
            <Table>
              <thead>
                <tr>
                  <Th>Lecturer</Th>
                  <Th>Status</Th>
                  <Th numeric>Campaigns</Th>
                  <Th numeric>Live</Th>
                  <Th>Last sign-in</Th>
                  <Th className="text-right">Actions</Th>
                </tr>
              </thead>
              <tbody>
                {rows.map((l) => (
                  <Tr key={l.id}>
                    <Td>
                      <div className="flex items-center gap-3">
                        <Avatar name={l.full_name} size="sm" />
                        <div className="min-w-0">
                          <div className="truncate font-medium">{l.full_name}</div>
                          <div className="truncate text-[12.5px] text-fg-muted">
                            {l.email}
                            {l.department ? ` · ${l.department}` : ""}
                          </div>
                        </div>
                      </div>
                    </Td>
                    <Td>
                      <StatusPill l={l} />
                    </Td>
                    <Td numeric>{num(l.campaigns)}</Td>
                    <Td numeric>{l.live_campaigns > 0 ? <span className="font-medium text-funding">{num(l.live_campaigns)}</span> : "0"}</Td>
                    <Td className="whitespace-nowrap text-fg-muted">
                      {l.last_login_at ? <span title={date(l.last_login_at)}>{relative(l.last_login_at)}</span> : "Never"}
                    </Td>
                    <Td>
                      <div className="flex justify-end gap-1.5">
                        {l.status === "invited" && (
                          <Button size="sm" variant="secondary" icon={<Send />} loading={resend.isPending && resend.variables?.id === l.id} onClick={() => resend.mutate(l)}>
                            Resend invite
                          </Button>
                        )}
                        {l.status === "deactivated" ? (
                          <Button size="sm" variant="secondary" icon={<UserCheck />} loading={reactivate.isPending && reactivate.variables === l.id} onClick={() => reactivate.mutate(l.id)}>
                            Reactivate
                          </Button>
                        ) : (
                          <Button size="sm" variant="ghost" icon={<UserX />} disabled={deactivate.isPending} onClick={() => askDeactivate(l)}>
                            Deactivate
                          </Button>
                        )}
                      </div>
                    </Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </TableWrap>
        )}
      </Card>

      <Notice tone="neutral" icon={Lock} title="What an admin cannot reach" className="mt-5">
        Proposals, wallets and ledgers, rubric scores and results all live inside each lecturer&apos;s campaigns. This page only
        shows accounts and counts. Deactivating a lecturer never deletes or changes their campaigns.
      </Notice>

      <AddLecturerDialog
        open={addOpen}
        onOpenChange={setAddOpen}
        onDone={() => {
          refresh();
        }}
      />

      <Dialog
        open={!!linkFor}
        onOpenChange={(o) => !o && setLinkFor(null)}
        title="Invitation link"
        description={linkFor ? `For ${linkFor.email}` : undefined}
        size="sm"
        footer={<Button onClick={() => setLinkFor(null)}>Done</Button>}
      >
        {linkFor && <DevLink link={linkFor.link} />}
      </Dialog>
    </>
  );
}

function AddLecturerDialog({ open, onOpenChange, onDone }: { open: boolean; onOpenChange: (o: boolean) => void; onDone: () => void }) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [dept, setDept] = useState("");
  const [errors, setErrors] = useState<{ full_name?: string; email?: string; form?: string }>({});
  const [result, setResult] = useState<InviteOut | null>(null);

  const reset = () => {
    setName("");
    setEmail("");
    setDept("");
    setErrors({});
    setResult(null);
  };

  const invite = useMutation({
    mutationFn: () =>
      api.post<InviteOut>("/admin/lecturers", { full_name: name.trim(), email: email.trim(), department: dept.trim() || null }),
    onSuccess: (r) => {
      setResult(r);
      toast.success(`${r.lecturer.full_name} was invited.`);
      onDone();
    },
    onError: (err) => {
      if (err instanceof ApiError && (err.field === "full_name" || err.field === "email")) setErrors({ [err.field]: err.message });
      else setErrors({ form: errorMessage(err) });
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const next: typeof errors = {};
    if (!name.trim()) next.full_name = "Enter the lecturer's full name.";
    if (!email.trim()) next.email = "Enter an email address.";
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) next.email = "That is not a valid email address.";
    setErrors(next);
    if (Object.keys(next).length === 0) invite.mutate();
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        onOpenChange(o);
        if (!o) setTimeout(reset, 200);
      }}
      title={result ? "Invitation created" : "Add a lecturer"}
      description={result ? undefined : "They will get a link to set their name and password."}
      size="sm"
      onSubmit={result ? undefined : submit}
      footer={
        result ? (
          <Button onClick={() => onOpenChange(false)}>Done</Button>
        ) : (
          <>
            <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" icon={<MailPlus />} loading={invite.isPending}>
              Send invitation
            </Button>
          </>
        )
      }
    >
      {result ? (
        <div className="space-y-3">
          <Notice tone="success">
            {result.lecturer.full_name} ({result.lecturer.email}) can now activate their account from the invitation.
          </Notice>
          {result.invite.dev_link && <DevLink link={result.invite.dev_link} />}
        </div>
      ) : (
        <div className="space-y-4">
          {errors.form && <Notice tone="danger">{errors.form}</Notice>}
          <Field label="Full name" htmlFor="lec-name" error={errors.full_name} required>
            <Input
              id="lec-name"
              value={name}
              autoFocus
              invalid={!!errors.full_name}
              onChange={(e) => {
                setName(e.target.value);
                setErrors((x) => ({ ...x, full_name: undefined }));
              }}
            />
          </Field>
          <Field label="Email" htmlFor="lec-email" error={errors.email} required>
            <Input
              id="lec-email"
              type="email"
              value={email}
              invalid={!!errors.email}
              onChange={(e) => {
                setEmail(e.target.value);
                setErrors((x) => ({ ...x, email: undefined }));
              }}
            />
          </Field>
          <Field label="Department" htmlFor="lec-dept" hint="Optional.">
            <Input id="lec-dept" value={dept} onChange={(e) => setDept(e.target.value)} />
          </Field>
        </div>
      )}
    </Dialog>
  );
}
