/**
 * How fresh a bus's GPS fix is, worked out on the device from `recorded_at`, so a bus whose
 * device stopped reporting (no network, power cut) never looks live. The device reports every
 * 5 to 10 seconds; under 2 minutes is live, 2 to 5 is late, over 5 the device is disconnected.
 */
export const GpsState = { Live: "live", Stale: "stale", Offline: "offline" } as const;
export type GpsState = (typeof GpsState)[keyof typeof GpsState];

const MS_PER_MINUTE = 60_000;
const GPS_STALE_MS = 2 * MS_PER_MINUTE;
export const GPS_OFFLINE_MS = 5 * MS_PER_MINUTE;

export function gpsStateOf(recordedAt: string, now: number): GpsState {
  const age = now - Date.parse(recordedAt);
  if (age > GPS_OFFLINE_MS) return GpsState.Offline;
  if (age > GPS_STALE_MS) return GpsState.Stale;
  return GpsState.Live;
}

/** Whole minutes since the fix (0 under a minute). */
export function gpsAgeMinutes(recordedAt: string, now: number): number {
  return Math.max(0, Math.floor((now - Date.parse(recordedAt)) / MS_PER_MINUTE));
}
