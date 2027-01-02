import { BusType, SEATS_BY_BUS_TYPE } from "@/features/lines/schema";
import type { BusCount } from "./schema";

/** The bus sizes the planner mixes, largest first (the server uses the same order). */
export const PLAN_TYPES: readonly BusType[] = [
  BusType.LargeBus,
  BusType.Midibus,
  BusType.Coaster,
  BusType.Minibus,
];

export function mixSeats(items: readonly BusCount[]): number {
  return items.reduce((total, item) => total + SEATS_BY_BUS_TYPE[item.bus_type] * item.count, 0);
}

/** The mix that seats everyone with the fewest empty seats, then the fewest buses. */
export function suggestMix(riders: number): BusCount[] {
  if (riders <= 0) return [];
  const sizes = PLAN_TYPES.map((type) => SEATS_BY_BUS_TYPE[type]);
  const limits = sizes.map((size) => Math.floor(riders / size) + 2);
  let best: { waste: number; buses: number; counts: number[] } | null = null;
  const counts = sizes.map(() => 0);
  const walk = (index: number) => {
    if (index === sizes.length) {
      const total = counts.reduce((sum, n, i) => sum + n * (sizes[i] ?? 0), 0);
      if (total < riders) return;
      const waste = total - riders;
      const buses = counts.reduce((sum, n) => sum + n, 0);
      if (!best || waste < best.waste || (waste === best.waste && buses < best.buses)) {
        best = { waste, buses, counts: [...counts] };
      }
      return;
    }
    for (let n = 0; n <= (limits[index] ?? 0); n += 1) {
      counts[index] = n;
      walk(index + 1);
    }
    counts[index] = 0;
  };
  walk(0);
  const chosen = best as { counts: number[] } | null;
  return PLAN_TYPES.flatMap((type, i) => {
    const n = chosen?.counts[i] ?? 0;
    return n ? [{ bus_type: type, count: n }] : [];
  });
}
