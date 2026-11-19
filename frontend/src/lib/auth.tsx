"use client";

import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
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

/**
 * Call after the signed-in identity changes (sign in, demo switch, accepted invite,
 * password reset). Drops everything cached for the previous visitor, then loads the new
 * user with a direct request. `fetchQuery` is not used on purpose: with the client's
 * default staleTime it would hand back the cached "nobody signed in" from a moment ago.
 */
export async function loadSignedInUser(qc: QueryClient): Promise<Me | null> {
  qc.clear();
  let fresh: Me | null = null;
  try {
    fresh = await api.get<Me>("/auth/me");
  } catch (err) {
    if (!(err instanceof ApiError && err.status === 401)) throw err;
  }
  qc.setQueryData(ME_KEY, fresh);
  return fresh;
}

/**
 * A `?next=` value that is safe to redirect to: a path on this site, or null.
 * Rejects full URLs and protocol-relative ones such as "//evil.example" or "/\evil.example".
 */
export function safeNext(raw: string | null | undefined): string | null {
  if (!raw || typeof window === "undefined") return null;
  if (!raw.startsWith("/") || raw[1] === "/" || raw[1] === "\\") return null;
  try {
    return new URL(raw, window.location.origin).origin === window.location.origin ? raw : null;
  } catch {
    return null;
  }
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
    case "student": {
      // Only a campaign where the student is in a team has a room to open.
      const room = me.memberships.find((m) => m.status !== "archived" && !!m.team_id);
      return room ? `/student/c/${room.campaign_id}/room` : "/student";
    }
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
