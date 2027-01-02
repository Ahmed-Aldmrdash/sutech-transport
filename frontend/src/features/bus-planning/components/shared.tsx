"use client";

import { useLocale, useTranslations } from "next-intl";
import { Badge } from "@/components/ui/badge";
import { Tone } from "@/components/ui/tone";
import { SessionStatus } from "@/features/auth/session/session-store";
import { useSession } from "@/features/auth/session/use-session";
import type { Locale } from "@/i18n/routing";
import { type Role } from "@/lib/auth/roles";
import { formatNumber } from "@/lib/format";
import { ExpiryState, type BusCount, type ExpiryStateValue } from "../schema";

export function useViewerRole(): Role | null {
  const state = useSession();
  return state.status === SessionStatus.SignedIn ? state.session.user.role : null;
}

/** "2 large buses + 1 Hiace", or "none". */
export function useMixText(): (items: readonly BusCount[] | null | undefined) => string {
  const t = useTranslations("desk.planning");
  const tAll = useTranslations();
  const locale = useLocale() as Locale;
  return (items) =>
    items && items.length > 0
      ? items
          .map((item) =>
            t("mixItem", {
              count: formatNumber(item.count, locale),
              type: tAll(`student.busType.${item.bus_type}`),
            }),
          )
          .join(t("mixJoin"))
      : t("mixNone");
}

/** A licence or an inspection that ends in the term, has ended, or is missing. */
export function ExpiryBadge({ state, label }: { state: ExpiryStateValue; label: string }) {
  const t = useTranslations("desk.planning.expiry");
  if (state === ExpiryState.Ok) return null;
  const tone = state === ExpiryState.ExpiresInTerm ? Tone.Warning : Tone.Danger;
  return (
    <Badge tone={tone}>
      {label}: {t(state)}
    </Badge>
  );
}
