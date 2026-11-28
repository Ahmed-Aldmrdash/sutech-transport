"use client";

import { SessionStatus } from "@/features/auth/session/session-store";
import { useSession } from "@/features/auth/session/use-session";
import { Role } from "@/lib/auth/roles";

/** Only the Transportation office adds, deletes and merges lines; the super admin watches. */
export function useCanEditLines(): boolean {
  const state = useSession();
  return state.status === SessionStatus.SignedIn && state.session.user.role === Role.Transport;
}
