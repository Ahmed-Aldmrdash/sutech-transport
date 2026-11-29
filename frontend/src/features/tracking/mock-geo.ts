import type { GeoPoint } from "./geo";
import { ROAD_PATHS } from "./mock-road-paths";

/**
 * Mock only. The office hasn't sent stop locations or the campus pin yet, so the demo bus
 * drives from the middle of its line's area to campus along a few rough points on the main
 * roads. Real positions come from the GPS device in each bus.
 */

/** The campus in 10th of Ramadan (the spot used in the first demo, 2026-10-31). */
export const MOCK_CAMPUS: GeoPoint = { lat: 30.23319, lng: 31.70602 };

const point = (lat: number, lng: number): GeoPoint => ({ lat, lng });

/** Rough points on the way out of Cairo, east to campus. */
const RING_ROAD_EAST = point(30.045, 31.405);
const SUEZ_ROAD_JUNCTION = point(30.118, 31.428);
const SHOROUK_EXIT = point(30.158, 31.6);
const CAIRO_EXIT = [SUEZ_ROAD_JUNCTION, SHOROUK_EXIT] as const;
const FROM_SOUTH = [RING_ROAD_EAST, ...CAIRO_EXIT] as const;

/**
 * Where each line's bus starts, and the road points it passes on the way to campus.
 * `npm run road-paths` turns these into routes along the real streets (mock-road-paths.ts).
 */
export const LINE_WAYPOINTS: Readonly<Record<string, readonly GeoPoint[]>> = {
  ln_01_1: [point(30.296, 31.745), point(30.26, 31.735)],
  ln_01_2: [point(30.31, 31.772), point(30.265, 31.74)],
  ln_02: [point(30.596, 32.271), point(30.42, 32.0), point(30.3, 31.82)],
  ln_03: [point(29.966, 32.55), point(30.07, 32.1), point(30.17, 31.8)],
  ln_04: [point(30.716, 31.259), point(30.587, 31.502), point(30.4, 31.65)],
  ln_05: [point(30.028, 31.468), point(30.07, 31.49), ...CAIRO_EXIT.slice(1)],
  ln_06: [point(30.059, 31.493), point(30.1, 31.53), SHOROUK_EXIT],
  ln_07: [point(30.128, 31.612), SHOROUK_EXIT],
  ln_08: [point(30.093, 31.64), point(30.13, 31.63), SHOROUK_EXIT],
  ln_09: [point(30.218, 31.468), point(30.19, 31.53), SHOROUK_EXIT],
  ln_10: [point(30.114, 31.345), ...CAIRO_EXIT],
  ln_11: [point(30.09, 31.322), ...CAIRO_EXIT],
  ln_12: [point(30.058, 31.343), point(30.08, 31.39), ...CAIRO_EXIT],
  ln_13: [point(30.072, 31.283), point(30.09, 31.33), ...CAIRO_EXIT],
  ln_14_1: [point(29.99, 31.152), point(30.0, 31.25), ...FROM_SOUTH],
  ln_14_2: [point(30.002, 31.17), point(30.0, 31.25), ...FROM_SOUTH],
  ln_15: [point(29.972, 30.94), point(29.99, 31.1), point(30.0, 31.25), ...FROM_SOUTH],
  ln_16: [point(30.012, 31.197), point(30.0, 31.25), ...FROM_SOUTH],
  ln_17: [point(29.96, 31.258), point(29.99, 31.32), ...FROM_SOUTH],
  ln_18: [point(30.008, 31.248), point(30.0, 31.29), ...FROM_SOUTH],
  ln_19: [point(30.018, 31.3), point(30.02, 31.36), ...FROM_SOUTH],
  ln_20: [point(30.466, 31.184), point(30.3, 31.4), point(30.22, 31.55)],
  ln_21: [point(29.85, 31.334), point(29.95, 31.36), ...FROM_SOUTH],
  ln_22: [point(29.97, 31.29), point(30.0, 31.35), ...FROM_SOUTH],
  ln_23: [point(30.124, 31.36), ...CAIRO_EXIT],
};

/** The waypoints of a line, ending at campus. */
export function mockWaypointsOf(lineId: string): GeoPoint[] {
  return [...(LINE_WAYPOINTS[lineId] ?? [SUEZ_ROAD_JUNCTION]), MOCK_CAMPUS];
}

/** The demo route of a line along the streets, ending at campus (waypoints if not generated). */
export function mockPathOf(lineId: string): GeoPoint[] {
  const road = ROAD_PATHS[lineId];
  if (!road) return mockWaypointsOf(lineId);
  return road.map(([lat, lng]) => ({ lat, lng }));
}

/**
 * Mock only: the GPS device on line 10's bus stopped reporting 7 minutes ago, so the demo
 * shows a disconnected device (grey pin, warning) next to the live ones.
 */
const OFFLINE_DEMO_LINE = "ln_10";
const OFFLINE_DEMO_MS = 7 * 60_000;
const LIVE_LAG_MS = 3000;

/** How long ago the line's device last reported. */
export function mockGpsLagMs(lineId: string): number {
  return lineId === OFFLINE_DEMO_LINE ? OFFLINE_DEMO_MS : LIVE_LAG_MS;
}
