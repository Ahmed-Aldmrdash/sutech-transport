import { recordAudit, type Bilingual } from "@/features/admin-system/mock-log";
import { AuditAction } from "@/features/admin-system/schema";
import { requireMockActor } from "@/features/auth/mock-token";
import { mockRidersOf } from "@/features/crew/mock-state";
import { MOCK_SEATS_BY_BUS, localized } from "@/features/lines/mock-builders";
import { BusType } from "@/features/lines/schema";
import { type MockLineSource } from "@/features/lines/mock-lines";
import {
  addMockLine,
  allMockLines,
  deleteMockLine,
  editMockLine,
  saveLineMove,
} from "@/features/lines/mock-lines-state";
import { moveRequestStops } from "@/features/requests/mock-state";
import { mockStudentRecords } from "@/features/subscriptions/mock-desk-students";
import { bookingOf, newMockId, saveBooking } from "@/features/subscriptions/mock-state";
import { SubscriptionStatus } from "@/features/subscriptions/schema";
import { MockHttpError, registerMock } from "@/lib/api/mock/mock-server";
import { Role } from "@/lib/auth/roles";
import {
  createLineEndpoint,
  deleteLineEndpoint,
  mergeLinesEndpoint,
  previewMergeLinesEndpoint,
} from "./api";
import { opsLineDetail, opsLines, requireLine } from "./mock-line-views";
import { CAMPUS_ARRIVAL_TIME, MergeMode, OpsErrorCode, type MergeLinesBody } from "./schema";

/** Adding, deleting and merging lines: the Transportation office only (the super admin views). */
const TRANSPORT_ONLY = [Role.Transport];
const HTTP = { Conflict: 409, Unprocessable: 422 };
/** A booking in one of these states makes its owner a subscriber, holding a seat. */
const HOLDING: readonly SubscriptionStatus[] = [
  SubscriptionStatus.Reserved,
  SubscriptionStatus.PaymentReview,
  SubscriptionStatus.Active,
];

function refuse(status: number, code: string, message: string): never {
  throw new MockHttpError(status, code, message);
}

/**
 * Everyone holding a seat on the line, with their stop: today's riders, and the bookings on it
 * that don't ride yet (waiting for payment) or ride another line for a few days.
 */
function subscribersOf(line: MockLineSource): Map<string, number> {
  const found = new Map(mockRidersOf(line).map((rider) => [rider.studentId, rider.stopOrder]));
  for (const { id } of mockStudentRecords()) {
    const booking = bookingOf(id);
    if (booking?.lineId !== line.lineId || !HOLDING.includes(booking.status)) continue;
    if (!found.has(id)) found.set(id, booking.stopOrder);
  }
  return found;
}

const lineTarget = (...lines: MockLineSource[]): Bilingual => ({
  ar: lines.map((line) => `خط ${line.code}`).join(" ← "),
  en: lines.map((line) => `Line ${line.code}`).join(" → "),
});

registerMock(createLineEndpoint, ({ body }, { token, language }) => {
  const account = requireMockActor(token, TRANSPORT_ONLY);
  const code = body.code.toLowerCase();
  if (allMockLines().some((line) => line.code.toLowerCase() === code)) {
    refuse(HTTP.Conflict, OpsErrorCode.LineCodeTaken, "Another line has this code.");
  }
  const times = body.stops.map((stop) => stop.pickup_time);
  const goUp = times.every((time, index) => index === 0 || time > (times[index - 1] ?? ""));
  if (!goUp || times.some((time) => time >= CAMPUS_ARRIVAL_TIME)) {
    refuse(HTTP.Unprocessable, OpsErrorCode.StopsNotInOrder, "Stop times must go up.");
  }
  const line: MockLineSource = {
    lineId: newMockId("ln"),
    code: body.code,
    nameAr: body.name_ar,
    nameEn: body.name_en,
    // A line needs no bus to open for booking: the office picks buses from the bookings.
    busType: body.bus_type ?? BusType.LargeBus,
    plate: body.plate ?? "",
    driver: {
      nameAr: body.driver?.name_ar ?? "",
      nameEn: body.driver?.name_en ?? "",
      phone: body.driver?.phone ?? "",
    },
    // A new line has no subscribers yet: every seat is free.
    seatsAvailable: body.total_seats ?? MOCK_SEATS_BY_BUS[body.bus_type ?? BusType.LargeBus],
    ...(body.total_seats !== undefined ? { totalSeats: body.total_seats } : {}),
    stops: body.stops.map((stop) => [stop.pickup_time, stop.name_ar, stop.name_en] as const),
  };
  addMockLine(line);
  recordAudit(account, AuditAction.LineCreated, lineTarget(line));
  return opsLineDetail(line, language, Date.now());
});

registerMock(deleteLineEndpoint, ({ params }, { token, language }) => {
  const account = requireMockActor(token, TRANSPORT_ONLY);
  const line = requireLine(params.line_id);
  if (subscribersOf(line).size > 0) {
    refuse(
      HTTP.Conflict,
      OpsErrorCode.LineHasSubscribers,
      "The line has subscribers: merge them into another line first.",
    );
  }
  deleteMockLine(line.lineId);
  recordAudit(account, AuditAction.LineDeleted, lineTarget(line));
  return opsLines(language);
});

/** What a merge moves, worked out the same way for the preview and for the merge itself. */
function planMerge(body: MergeLinesBody) {
  if (body.from_line_id === body.into_line_id) {
    refuse(HTTP.Unprocessable, OpsErrorCode.SameLine, "Pick two different lines.");
  }
  const from = requireLine(body.from_line_id);
  const into = requireLine(body.into_line_id);
  const all = from.stops.map((_stop, index) => index + 1);
  const chosen = new Set(body.mode === MergeMode.Full ? all : body.stop_orders);
  const orders = all.filter((order) => chosen.has(order));
  if (orders.length === 0) {
    refuse(HTTP.Unprocessable, OpsErrorCode.NoStopsChosen, "Pick at least one stop.");
  }
  const subscribers = subscribersOf(from);
  const moving = [...subscribers].filter(([, order]) => orders.includes(order));
  const staying = subscribersOf(into);
  const after = staying.size + moving.filter(([id]) => !staying.has(id)).length;
  const seats = MOCK_SEATS_BY_BUS[into.busType];
  return {
    from,
    into,
    orders,
    moving,
    seats,
    after,
    fits: after <= seats,
    // Every stop moving is a full merge, even when the office picked them one by one.
    whole: orders.length === from.stops.length,
  };
}

registerMock(previewMergeLinesEndpoint, ({ body }, { token, language }) => {
  requireMockActor(token, TRANSPORT_ONLY);
  const plan = planMerge(body);
  return {
    moving_students: plan.moving.length,
    into_seats: plan.seats,
    into_subscribers_after: plan.after,
    fits: plan.fits,
    stops_moving: plan.orders.map((order) => {
      const [time, nameAr = "", nameEn = ""] = plan.from.stops[order - 1] ?? [];
      return {
        order,
        name: localized(language, nameAr, nameEn),
        pickup_time: time ?? null,
        students: plan.moving.filter(([, stop]) => stop === order).length,
      };
    }),
  };
});

/**
 * Where every stop of the two lines ends up, and the lines' new stops. A stop is named by its
 * line and 1-based position, which changes when stops join or leave a line.
 */
function mergedStops({ from, into, orders }: ReturnType<typeof planMerge>) {
  const moved = from.stops.filter((_stop, index) => orders.includes(index + 1));
  const kept = from.stops.filter((_stop, index) => !orders.includes(index + 1));
  const joined = [...into.stops, ...moved].sort((a, b) => a[0].localeCompare(b[0]));
  const newPlaceOf = (lineId: string, order: number) => {
    const line = lineId === from.lineId ? from : lineId === into.lineId ? into : null;
    const stop = line?.stops[order - 1];
    if (!stop) return null;
    const stays = line === from && !orders.includes(order);
    return stays
      ? { lineId: from.lineId, stopOrder: kept.indexOf(stop) + 1 }
      : { lineId: into.lineId, stopOrder: joined.indexOf(stop) + 1 };
  };
  return { kept, joined, newPlaceOf };
}

registerMock(mergeLinesEndpoint, ({ body }, { token, language }) => {
  const account = requireMockActor(token, TRANSPORT_ONLY);
  const now = Date.now();
  const plan = planMerge(body);
  const { from, into, moving, whole } = plan;
  if (!plan.fits) {
    refuse(HTTP.Conflict, OpsErrorCode.NotEnoughSeats, "The other line has no room for them.");
  }
  const { kept, joined, newPlaceOf } = mergedStops(plan);
  // Counted before anything changes.
  const intoRiders = mockRidersOf(into).length;
  const fromRiders = mockRidersOf(from);
  const leaving = fromRiders.filter((rider) => plan.orders.includes(rider.stopOrder)).length;
  const students = mockStudentRecords();

  // Bookings and line change requests point at stops by position: move them with their stop.
  for (const { id } of students) {
    const booking = bookingOf(id);
    const place = booking && newPlaceOf(booking.lineId, booking.stopOrder);
    if (booking && place) saveBooking(id, { ...booking, ...place });
  }
  moveRequestStops(newPlaceOf);

  editMockLine(into.lineId, {
    stops: joined,
    seatsAvailable: Math.max(0, MOCK_SEATS_BY_BUS[into.busType] - intoRiders - leaving),
  });
  if (whole) {
    deleteMockLine(from.lineId);
  } else {
    const staying = fromRiders.length - leaving;
    editMockLine(from.lineId, {
      stops: kept,
      seatsAvailable: Math.max(0, MOCK_SEATS_BY_BUS[from.busType] - staying),
    });
  }

  // Tell each student who moved (their guardians see the same record).
  for (const [userId, order] of moving) {
    if (!students.some((student) => student.id === userId)) continue;
    const stop = from.stops[order - 1];
    if (!stop) continue;
    const [time, nameAr, nameEn] = stop;
    saveLineMove({
      moveId: newMockId("mov"),
      userId,
      at: now,
      lineCode: into.code,
      stop: { time, nameAr, nameEn },
    });
  }

  const counts = { stops: String(plan.orders.length), students: String(moving.length) };
  recordAudit(
    account,
    AuditAction.LinesMerged,
    lineTarget(from, into),
    {
      ar: `${whole ? "دمج كامل" : "دمج جزئي"} · محطات: ${counts.stops} · طلاب: ${counts.students}`,
      en: `${whole ? "Full" : "Partial"} merge · stops: ${counts.stops} · students: ${counts.students}`,
    },
    now,
  );
  return {
    into_line: opsLineDetail(requireLine(into.lineId), language, now),
    from_line_deleted: whole,
    moved_students: moving.length,
  };
});
