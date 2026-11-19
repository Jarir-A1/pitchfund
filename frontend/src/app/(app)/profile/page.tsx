"use client";

import { useQuery } from "@tanstack/react-query";
import { BadgeCheck, Pencil } from "lucide-react";
import { useState } from "react";
import { Crumbs } from "@/components/shell/crumbs";
import { ChangePasswordDialog, EditNameDialog, FairnessCard, NoticesCard, SessionCard, WalletsCard } from "@/components/account/profile-cards";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardBody, CardHeader } from "@/components/ui/card";
import { KeyValue } from "@/components/ui/data";
import { Notice, Skeleton } from "@/components/ui/feedback";
import { Avatar } from "@/components/ui/identity";
import { PageHeader, Split } from "@/components/ui/page";
import { errorMessage } from "@/lib/api";
import { ROLE_LABEL, useMe } from "@/lib/auth";
import { date, relative } from "@/lib/format";
import { accountApi, accountKeys } from "@/lib/queries/account";

const INVESTOR_TYPE: Record<string, string> = {
  alumni: "Alumni",
  industry: "Industry professional",
  academic: "Academic",
  other: "Other",
};

export default function ProfilePage() {
  const { data: me } = useMe();
  const profile = useQuery({ queryKey: accountKeys.profile, queryFn: accountApi.profile });
  const [pwOpen, setPwOpen] = useState(false);
  const [nameOpen, setNameOpen] = useState(false);

  if (!me) return <Skeleton className="h-64" />;

  const role = me.user.role;
  const participant = role === "student" || role === "investor";
  const participantMemberships = me.memberships.filter((m) => m.role === "student" || m.role === "investor");
  const p = profile.data;

  const details = [
    { label: "Role", value: ROLE_LABEL[role] },
    ...(role === "student" ? [{ label: "Campaigns joined", value: <span className="num">{participantMemberships.length}</span> }] : []),
    ...(role === "investor"
      ? [
          { label: "Investor type", value: me.user.investor_type ? (INVESTOR_TYPE[me.user.investor_type] ?? me.user.investor_type) : "Not set" },
          ...(p?.organisation ? [{ label: "Organisation", value: p.organisation }] : []),
        ]
      : []),
    ...(role === "lecturer" || role === "admin" ? [{ label: "Department", value: p?.department ?? "Not set" }] : []),
    ...(role === "lecturer" ? [{ label: "Campaigns", value: <span className="num">{me.memberships.length}</span> }] : []),
    { label: "Member since", value: date(me.user.created_at) },
    ...(p?.last_login_at ? [{ label: "Last sign-in", value: relative(p.last_login_at) }] : []),
  ];

  return (
    <>
      <Crumbs items={[{ label: "Profile" }]} />
      <PageHeader title="Profile" description="Your account, your wallets and your privacy choices." />
      <Split
        main={
          <>
            <Card>
              <CardBody className="flex flex-wrap items-center gap-4">
                <Avatar name={me.user.full_name} size="lg" />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-[18px] font-semibold">{me.user.full_name}</h2>
                    <Badge tone="primary">{ROLE_LABEL[role]}</Badge>
                    {me.user.email_verified ? (
                      <Badge tone="success" icon={<BadgeCheck />}>Email confirmed</Badge>
                    ) : (
                      <Badge tone="warning" dot>Email not confirmed</Badge>
                    )}
                  </div>
                  <p className="mt-0.5 break-all text-[13.5px] text-fg-muted">{me.user.email}</p>
                </div>
                <Button variant="secondary" size="sm" icon={<Pencil />} onClick={() => setNameOpen(true)}>
                  Edit name
                </Button>
              </CardBody>
            </Card>

            <Card>
              <CardHeader title="Account details" />
              <CardBody>
                {profile.isError ? (
                  <Notice tone="warning">{errorMessage(profile.error)}</Notice>
                ) : (
                  <KeyValue items={details} />
                )}
              </CardBody>
            </Card>

            {participant && participantMemberships.length > 0 && <WalletsCard memberships={participantMemberships} />}
            {role === "student" && <FairnessCard />}
            {participant && participantMemberships.length > 0 && <NoticesCard memberships={participantMemberships} />}
          </>
        }
        aside={<SessionCard me={me} profile={p} onChangePassword={() => setPwOpen(true)} />}
      />
      {pwOpen && <ChangePasswordDialog onClose={() => setPwOpen(false)} />}
      {nameOpen && <EditNameDialog onClose={() => setNameOpen(false)} current={me.user.full_name} />}
    </>
  );
}
