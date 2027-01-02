import { isMockServiceDay, mockRidersOf, officeOutboundTrip } from "@/features/crew/mock-state";
import { MOCK_SEATS_BY_BUS, localized, toLineSummary } from "@/features/lines/mock-builders";
import { type MockLineSource } from "@/features/lines/mock-lines";
import { allMockLines } from "@/features/lines/mock-lines-state";
import { seatsHeldOn } from "@/features/subscriptions/mock-state";
import { cairoNow } from "@/lib/api/mock/cairo-clock";
import { MockHttpError } from "@/lib/api/mock/mock-server";
import { OpsErrorCode, type OpsLine, type OpsLineDetail, type OpsLines } from "./schema";

/** The office's lines as the mock answers them, shared by its read and write handlers. */

const HTTP_NOT_FOUND = 404;

export function requireLine(lineId: string): MockLineSource {
  const line = allMockLines().find((item) => item.lineId === lineId);
  if (!line) throw new MockHttpError(HTTP_NOT_FOUND, OpsErrorCode.LineNotFound, "No such line.");
  return line;
}

/** Today's outbound trip id of a line, or null on a day without buses. */
export function todayTripId(line: MockLineSource, now: number): string | null {
  const today = cairoNow(new Date(now)).date;
  const weekday = new Date(`${today}T12:00:00Z`).getUTCDay();
  if (!isMockServiceDay(today, weekday)) return null;
  return officeOutboundTrip(line, today, now).trip.tripId;
}

function toOpsLine(line: MockLineSource, language: string): OpsLine {
  const seats = line.totalSeats ?? MOCK_SEATS_BY_BUS[line.busType];
  const reserved = seatsHeldOn(line.lineId);
  const subscribers = mockRidersOf(line).length;
  return {
    line: toLineSummary(line, language),
    bus: line.plate
      ? {
          plate: line.plate,
          bus_type: line.busType,
          seats,
          driver_name: localized(language, line.driver.nameAr, line.driver.nameEn),
          driver_phone: line.driver.phone,
        }
      : null,
    seats,
    buses_count: line.plate ? 1 : 0,
    stops: line.stops.length,
    first_pickup: line.stops[0]?.[0] ?? null,
    subscribers,
    reserved,
    seats_free: Math.max(0, seats - subscribers - reserved),
  };
}

export function opsLines(language: string): OpsLines {
  const items = allMockLines().map((line) => toOpsLine(line, language));
  const sum = (pick: (line: OpsLine) => number) => items.reduce((total, l) => total + pick(l), 0);
  return {
    items,
    totals: {
      lines: items.length,
      seats: sum((line) => line.seats ?? line.bus?.seats ?? 0),
      subscribers: sum((line) => line.subscribers),
      seats_free: sum((line) => line.seats_free),
    },
  };
}

/** Stop pins the office set in this mock session, by "<line id>:<stop order>". */
export const mockStopLocations = new Map<string, { lat: number; lng: number }>();

export function opsLineDetail(line: MockLineSource, language: string, now: number): OpsLineDetail {
  const riders = mockRidersOf(line);
  const stopOf = (order: number) => line.stops[order - 1];
  return {
    ...toOpsLine(line, language),
    stops_list: line.stops.map(([time, nameAr, nameEn], index) => ({
      order: index + 1,
      name: localized(language, nameAr, nameEn),
      pickup_time: time,
      subscribers: riders.filter((rider) => rider.stopOrder === index + 1).length,
      stop_id: `${line.lineId}:${index + 1}`,
      location: mockStopLocations.get(`${line.lineId}:${index + 1}`) ?? null,
    })),
    students: riders.map((rider) => ({
      student_id: rider.studentId,
      identifier: rider.identifier,
      name: localized(language, rider.nameAr, rider.nameEn),
      stop_order: rider.stopOrder,
      stop_name: localized(
        language,
        stopOf(rider.stopOrder)?.[1] ?? "",
        stopOf(rider.stopOrder)?.[2] ?? "",
      ),
      pickup_time: stopOf(rider.stopOrder)?.[0] ?? null,
    })),
    today_trip_id: todayTripId(line, now),
  };
}
