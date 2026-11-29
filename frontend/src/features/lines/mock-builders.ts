import {
  BusType,
  type Bus,
  type Line,
  type LineDetail,
  type LineSummary,
  type Stop,
} from "./schema";
import { type MockLineSource } from "./mock-lines";
import { allMockLines } from "./mock-lines-state";
import { mockReturnTime } from "./mock-timetable";

/** One term on any line costs 15,000 EGP (registration letter, Fall 2026). */
export const MOCK_TERM_PRICE_PIASTERS = 1_500_000;

/**
 * The university's Routes file: every line reaches campus ("جامعة السويدي") at 8:30. Ahmed,
 * 2026-11-13: follow the file (an earlier note had 8:45 to 9:00).
 */
export const MOCK_CAMPUS_ARRIVAL = { from: "08:30", to: "08:30" } as const;

/** Seats by bus type. Estimates until the bus company sends the exact count per bus. */
export const MOCK_SEATS_BY_BUS: Record<BusType, number> = {
  [BusType.Minibus]: 14,
  [BusType.Coaster]: 21,
  [BusType.Midibus]: 33, // TODO: confirm with the transport office (not mentioned in the 2026-11-22 meeting)
  [BusType.LargeBus]: 50,
};

/** Picks the Arabic or English text, as the server does from Accept-Language. */
export function localized(language: string, arabic: string, english: string): string {
  return language === "en" ? english : arabic;
}

export function findMockLine(lineId: string): MockLineSource | undefined {
  return allMockLines().find((line) => line.lineId === lineId);
}

export function mockStopId(lineId: string, order: number): string {
  return `${lineId}_s${order}`;
}

export function toLineSummary(source: MockLineSource, language: string): LineSummary {
  return {
    line_id: source.lineId,
    code: source.code,
    name: localized(language, source.nameAr, source.nameEn),
  };
}

function toStops(source: MockLineSource, language: string): Stop[] {
  return source.stops.map(([time, nameAr, nameEn, noteAr, noteEn], index) => ({
    stop_id: mockStopId(source.lineId, index + 1),
    order: index + 1,
    name: localized(language, nameAr, nameEn),
    note: noteAr && noteEn ? localized(language, noteAr, noteEn) : null,
    pickup_time: time,
    location: null,
  }));
}

export function toLine(source: MockLineSource, language: string, seatsHeld: number): Line {
  return {
    ...toLineSummary(source, language),
    name_ar: source.nameAr,
    name_en: source.nameEn,
    price_piasters: MOCK_TERM_PRICE_PIASTERS,
    bus_type: source.busType,
    seats_total: MOCK_SEATS_BY_BUS[source.busType],
    seats_available: Math.max(0, source.seatsAvailable - seatsHeld),
    stop_count: source.stops.length,
    first_pickup_time: source.stops[0]?.[0] ?? null,
    campus_arrival: MOCK_CAMPUS_ARRIVAL,
    return_departure_time: mockReturnTime(source.lineId),
  };
}

/** The bus and its driver. The driver's mobile only when the caller rides this line. */
export function toBus(source: MockLineSource, language: string, withPhone: boolean): Bus {
  return {
    bus_type: source.busType,
    plate: source.plate,
    driver: {
      name: localized(language, source.driver.nameAr, source.driver.nameEn),
      phone: withPhone ? source.driver.phone : null,
    },
  };
}

export function toLineDetail(
  source: MockLineSource,
  language: string,
  seatsHeld: number,
  withPhone: boolean,
): LineDetail {
  return {
    ...toLine(source, language, seatsHeld),
    bus: toBus(source, language, withPhone),
    stops: toStops(source, language),
  };
}
