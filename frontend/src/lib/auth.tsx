"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useCallback } from "react";
import { api, ApiError } from "@/lib/api";

export type Role = "admin" | "lecturer" | "student" | "investor";

export type Membership = {
  campaign_id: string;
  title: string;
  status: string;
  role: string;
  team_id?: string | null;
  team_name?: string | null;
  owner_name?: string | null;
};

export type Me = {
  user: {
    id: string;
    email: string;
    full_name: string;
    role: Role;
    investor_type?: string | null;
    email_verified?: boolean;
    created_at?: string;
  };
  memberships: Membership[];
  demo_mode: boolean;
  impersonating?: boolean;
};

export const ME_KEY = ["me"] as const;

/** The signed-in user. `data` is null when nobody is signed in. */
export function useMe() {
  return useQuery<Me | null>({
    queryKey: ME_KEY,
    queryFn: async () => {
      try {
        return await api.get<Me>("/auth/me");
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) return null;
        throw err;
      }
    },
    staleTime: 60_000,
  });
}

/** Where each role lands after signing in. */
export function homeFor(me: Me | null | undefined): string {
  if (!me) return "/login";
  const first = me.memberships.find((m) => m.status !== "archived") ?? me.memberships[0];
  switch (me.user.role) {
    case "admin":
      return "/admin";
    case "lecturer":
      return "/lecturer";
    case "student":
      return first ? `/student/c/${first.campaign_id}/room` : "/student";
    case "investor":
      return first ? `/investor/c/${first.campaign_id}/browse` : "/investor";
    default:
      return "/login";
  }
}

export function useSignOut() {
  const qc = useQueryClient();
  const router = useRouter();
  return useCallback(async () => {
    try {
      await api.post("/auth/logout");
    } finally {
      qc.clear();
      qc.setQueryData(ME_KEY, null);
      router.replace("/login");
    }
  }, [qc, router]);
}

export const ROLE_LABEL: Record<Role, string> = {
  admin: "Administrator",
  lecturer: "Lecturer",
  student: "Student team",
  investor: "Investor",
};
