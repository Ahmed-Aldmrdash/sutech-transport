import { describe, expect, it } from "vitest";
import { GpsState, gpsAgeMinutes, gpsStateOf } from "./gps-state";

const NOW = Date.parse("2026-11-15T05:30:00Z");
const ago = (ms: number) => new Date(NOW - ms).toISOString();
const MINUTE = 60_000;

describe("gpsStateOf", () => {
  it("is live up to 2 minutes, late up to 5, then the device is disconnected", () => {
    expect(gpsStateOf(ago(3000), NOW)).toBe(GpsState.Live);
    expect(gpsStateOf(ago(2 * MINUTE), NOW)).toBe(GpsState.Live);
    expect(gpsStateOf(ago(2 * MINUTE + 1), NOW)).toBe(GpsState.Stale);
    expect(gpsStateOf(ago(5 * MINUTE), NOW)).toBe(GpsState.Stale);
    expect(gpsStateOf(ago(5 * MINUTE + 1), NOW)).toBe(GpsState.Offline);
  });

  it("counts whole minutes", () => {
    expect(gpsAgeMinutes(ago(59_000), NOW)).toBe(0);
    expect(gpsAgeMinutes(ago(7 * MINUTE + 10_000), NOW)).toBe(7);
  });
});
