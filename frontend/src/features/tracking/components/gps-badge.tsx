"use client";

import { SatelliteDish } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { Badge } from "@/components/ui/badge";
import { Tone } from "@/components/ui/tone";
import type { Locale } from "@/i18n/routing";
import { formatNumber } from "@/lib/format";
import { GpsState, gpsAgeMinutes, gpsStateOf } from "../gps-state";

const TONE: Record<GpsState, Tone> = {
  [GpsState.Live]: Tone.Success,
  [GpsState.Stale]: Tone.Warning,
  [GpsState.Offline]: Tone.Neutral,
};

/** "GPS live", "GPS late · 3 min" or "Device disconnected · 7 min". */
export function GpsBadge({ recordedAt, now }: { recordedAt: string; now: number }) {
  const t = useTranslations("tracking.gps");
  const locale = useLocale() as Locale;
  const state = gpsStateOf(recordedAt, now);
  const minutes = formatNumber(gpsAgeMinutes(recordedAt, now), locale);
  return (
    <Badge tone={TONE[state]} icon={<SatelliteDish />}>
      {t(`badge.${state}`, { minutes })}
    </Badge>
  );
}
