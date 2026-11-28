import { MOCK_ACCOUNTS } from "@/features/auth/mock-accounts";
import { requireMockActor } from "@/features/auth/mock-token";
import { recordAudit } from "@/features/admin-system/mock-log";
import { AuditAction } from "@/features/admin-system/schema";
import { mockRidersOf, type MockRider } from "@/features/crew/mock-state";
import { MOCK_SEATS_BY_BUS, localized, toLineSummary } from "@/features/lines/mock-builders";
import type { MockLineSource } from "@/features/lines/mock-lines";
import {
  addMockLine,
  deleteMockLine,
  findMockLine,
  isMockLineCodeTaken,
  recordLineMove,
  saveMockLine,
  type MockStoredFiller,
} from "@/features/lines/mock-lines-state";
import { MOCK_DESK_STUDENTS } from "@/features/subscriptions/mock-desk-students";
import { bookingOf, saveBooking, seatsHeldOn } from "@/features/subscriptions/mock-state";
import { SubscriptionStatus } from "@/features/subscriptions/schema";
import { toMinutes } from "@/lib/api/mock/cairo-clock";
import { MockHttpError, registerMock } from "@/lib/api/mock/mock-server";
import { Role } from "@/lib/auth/roles";
import {
  createLineEndpoint,
  deleteLineEndpoint,
  mergeLinesEndpoint,
  previewMergeEndpoint,
} from "./api";
import {
  LineAdminErrorCode,
  MergeMode,
  OpsErrorCode,
  type MergeLinesBody,
  type MergePreview,
} from "./schema";

/**
 * Mock only: the Transportation office adds, deletes and merges lines (meeting of 2026-11-22).
 * Changes live in the lines overlay (`mock-lines-state.ts`), so every page sees them.
 */

const HTTP = { NotFound: 404, Conflict: 409, Unprocessable: 422 } as const;
const LINE_EDITORS = [Role.Transport];
/** Bookings that hold a seat before the rider is active. */
const HELD_STATUSES: readonly SubscriptionStatus[] = [
  SubscriptionStatus.Reserved,
  SubscriptionStatus.PaymentReview,
];

type StopSource = MockLineSource["stops"][number];

function requireLine(lineId: string): MockLineSource {
  const line = findMockLine(lineId);
  if (!line) throw new MockHttpError(HTTP.NotFound, OpsErrorCode.LineNotFound, "No such line.");
  return line;
}

/** Everyone holding a seat on the line: riders, plus bookings still waiting for payment. */
function seatsTaken(line: MockLineSource): number {
  return mockRidersOf(line).length + seatsHeldOn(line.lineId);
}

// ---------------------------------------------------------------------------------------------
// Add

registerMock(createLineEndpoint, ({ body }, { token, language }) => {
  const account = requireMockActor(token, LINE_EDITORS);
  if (isMockLineCodeTaken(body.code)) {
    throw new MockHttpError(HTTP.Conflict, LineAdminErrorCode.LineCodeTaken, "Number taken.");
  }
  const times = body.stops.map((stop) => toMinutes(stop.pickup_time));
  if (times.some((time, index) => index > 0 && time <= (times[index - 1] ?? 0))) {
    throw new MockHttpError(
      HTTP.Unprocessable,
      LineAdminErrorCode.StopsNotInOrder,
      "Pick-up times must go up.",
    );
  }
  const line: MockLineSource = {
    lineId: `ln_x_${crypto.randomUUID().slice(0, 8)}`,
    code: body.code,
    nameAr: body.name_ar,
    nameEn: body.name_en,
    busType: body.bus_type,
    plate: body.plate,
    driver: { nameAr: body.driver.name_ar, nameEn: body.driver.name_en, phone: body.driver.phone },
    seatsAvailable: MOCK_SEATS_BY_BUS[body.bus_type],
    stops: body.stops.map((stop) => [stop.pickup_time, stop.name_ar, stop.name_en] as const),
  };
  addMockLine(line);
  recordAudit(
    account,
    AuditAction.LineCreated,
    { ar: `خط ${line.code} · ${line.nameAr}`, en: `Line ${line.code} · ${line.nameEn}` },
    {
      ar: `${line.stops.length} محطات · ${line.plate}`,
      en: `${line.stops.length} stops · ${line.plate}`,
    },
  );
  const seats = MOCK_SEATS_BY_BUS[line.busType];
  return {
    line: toLineSummary(line, language),
    bus: {
      plate: line.plate,
      bus_type: line.busType,
      seats,
      driver_name: localized(language, line.driver.nameAr, line.driver.nameEn),
      driver_phone: line.driver.phone,
    },
    stops: line.stops.length,
    first_pickup: line.stops[0]?.[0] ?? null,
    subscribers: 0,
    reserved: 0,
    seats_free: seats,
    stops_list: line.stops.map(([time, nameAr, nameEn], index) => ({
      order: index + 1,
      name: localized(language, nameAr, nameEn),
      pickup_time: time,
      subscribers: 0,
    })),
    students: [],
    today_trip_id: null,
  };
});

// ---------------------------------------------------------------------------------------------
// Delete

registerMock(deleteLineEndpoint, ({ params }, { token }) => {
  const account = requireMockActor(token, LINE_EDITORS);
  const line = requireLine(params.line_id);
  if (seatsTaken(line) > 0) {
    throw new MockHttpError(
      HTTP.Conflict,
      LineAdminErrorCode.LineHasSubscribers,
      "Move its subscribers first.",
    );
  }
  deleteMockLine(line.lineId);
  recordAudit(account, AuditAction.LineDeleted, {
    ar: `خط ${line.code} · ${line.nameAr}`,
    en: `Line ${line.code} · ${line.nameEn}`,
  });
  return { deleted: true as const };
});

// ---------------------------------------------------------------------------------------------
// Merge

interface MergePlan {
  from: MockLineSource;
  into: MockLineSource;
  /** Stops of `from` that move, by their order on it. */
  moving: Set<number>;
  deletesFrom: boolean;
  /** The merged line's stops, sorted by time, with where each came from. */
  merged: { stop: StopSource; source: "into" | "from"; oldOrder: number }[];
  movingRiders: MockRider[];
  /** Bookings waiting for payment at the moving stops (they hold seats too). */
  movingHeld: string[];
}

/** Ids with a booking the mock may move: the demo accounts and the desk's students. */
function bookingHolders(): string[] {
  return [
    ...MOCK_ACCOUNTS.map(({ user }) => user.id),
    ...MOCK_DESK_STUDENTS.map((student) => student.id),
  ];
}

function planMerge(body: MergeLinesBody): MergePlan {
  if (body.from_line_id === body.into_line_id) {
    throw new MockHttpError(HTTP.Unprocessable, LineAdminErrorCode.SameLine, "Pick two lines.");
  }
  const from = requireLine(body.from_line_id);
  const into = requireLine(body.into_line_id);
  const all = from.stops.map((_, index) => index + 1);
  const chosen =
    body.mode === MergeMode.Full
      ? all
      : all.filter((order) => (body.stop_orders ?? []).includes(order));
  if (chosen.length === 0) {
    throw new MockHttpError(HTTP.Unprocessable, LineAdminErrorCode.NoStopsChosen, "Pick stops.");
  }
  const moving = new Set(chosen);
  const merged = [
    ...into.stops.map((stop, index) => ({ stop, source: "into" as const, oldOrder: index + 1 })),
    ...from.stops
      .map((stop, index) => ({ stop, source: "from" as const, oldOrder: index + 1 }))
      .filter((entry) => moving.has(entry.oldOrder)),
  ].sort((a, b) => toMinutes(a.stop[0]) - toMinutes(b.stop[0]));
  const movingRiders = mockRidersOf(from).filter((rider) => moving.has(rider.stopOrder));
  const riderIds = new Set(movingRiders.map((rider) => rider.studentId));
  const movingHeld = bookingHolders().filter((id) => {
    const booking = bookingOf(id);
    return (
      !riderIds.has(id) &&
      booking?.lineId === from.lineId &&
      moving.has(booking.stopOrder) &&
      !booking.seeded &&
      HELD_STATUSES.includes(booking.status)
    );
  });
  return {
    from,
    into,
    moving,
    deletesFrom: chosen.length === from.stops.length,
    merged,
    movingRiders,
    movingHeld,
  };
}

function previewOf(plan: MergePlan, mode: MergeMode, language: string): MergePreview {
  const seats = MOCK_SEATS_BY_BUS[plan.into.busType];
  const before = seatsTaken(plan.into);
  const movingCount = plan.movingRiders.length + plan.movingHeld.length;
  const after = before + movingCount;
  return {
    from_line: toLineSummary(plan.from, language),
    into_line: toLineSummary(plan.into, language),
    mode: plan.deletesFrom ? MergeMode.Full : mode,
    stops_moving: plan.merged.flatMap((entry, index) =>
      entry.source === "from"
        ? [
            {
              order: index + 1,
              name: localized(language, entry.stop[1], entry.stop[2]),
              pickup_time: entry.stop[0],
            },
          ]
        : [],
    ),
    moving_students: movingCount,
    into_seats: seats,
    into_subscribers_before: before,
    into_subscribers_after: after,
    fits: after <= seats,
    deletes_from_line: plan.deletesFrom,
  };
}

registerMock(previewMergeEndpoint, ({ body }, { token, language }) => {
  requireMockActor(token, LINE_EDITORS);
  return previewOf(planMerge(body), body.mode, language);
});

const fillerOf = (rider: MockRider, stopOrder: number): MockStoredFiller => ({
  studentId: rider.studentId,
  nameAr: rider.nameAr,
  nameEn: rider.nameEn,
  identifier: rider.identifier,
  stopOrder,
});

registerMock(mergeLinesEndpoint, ({ body }, { token, language }) => {
  const account = requireMockActor(token, LINE_EDITORS);
  const plan = planMerge(body);
  const preview = previewOf(plan, body.mode, language);
  if (!preview.fits) {
    throw new MockHttpError(
      HTTP.Unprocessable,
      LineAdminErrorCode.NotEnoughSeats,
      "The bus hasn't the seats for everyone moving.",
    );
  }
  const { from, into, moving, merged } = plan;
  const now = Date.now();
  // Read before any booking moves: the made-up riders fill whatever seats look free.
  const fromRiders = mockRidersOf(from);
  const intoRiders = mockRidersOf(into);

  // The stops' new order on each line.
  const intoOrder = new Map<string, number>();
  merged.forEach((entry, index) => intoOrder.set(`${entry.source}:${entry.oldOrder}`, index + 1));
  const staying = from.stops
    .map((stop, index) => ({ stop, oldOrder: index + 1 }))
    .filter((entry) => !moving.has(entry.oldOrder));
  const fromOrder = new Map(staying.map((entry, index) => [entry.oldOrder, index + 1]));

  // Demo accounts and desk students: their bookings follow their stop.
  const holders = new Set(bookingHolders());
  const movedAccounts: { userId: string; stopOrder: number }[] = [];
  for (const id of holders) {
    const booking = bookingOf(id);
    if (!booking) continue;
    if (booking.lineId === into.lineId) {
      const order = intoOrder.get(`into:${booking.stopOrder}`) ?? booking.stopOrder;
      saveBooking(id, { ...booking, stopOrder: order });
    } else if (booking.lineId === from.lineId) {
      if (moving.has(booking.stopOrder)) {
        const order = intoOrder.get(`from:${booking.stopOrder}`) ?? 1;
        saveBooking(id, { ...booking, lineId: into.lineId, stopOrder: order });
        movedAccounts.push({ userId: id, stopOrder: order });
      } else {
        saveBooking(id, { ...booking, stopOrder: fromOrder.get(booking.stopOrder) ?? 1 });
      }
    }
  }

  // Made-up riders: stored from now on, so the moved ones stay on the new line.
  const isFiller = (rider: MockRider) => !holders.has(rider.studentId);
  const intoFillers = [
    ...intoRiders
      .filter(isFiller)
      .map((rider) => fillerOf(rider, intoOrder.get(`into:${rider.stopOrder}`) ?? 1)),
    ...plan.movingRiders
      .filter(isFiller)
      .map((rider) => fillerOf(rider, intoOrder.get(`from:${rider.stopOrder}`) ?? 1)),
  ];
  const fromFillers = fromRiders
    .filter((rider) => isFiller(rider) && !moving.has(rider.stopOrder))
    .map((rider) => fillerOf(rider, fromOrder.get(rider.stopOrder) ?? 1));

  const intoSeats = MOCK_SEATS_BY_BUS[into.busType];
  const newInto: MockLineSource = {
    ...into,
    stops: merged.map((entry) => entry.stop),
    seatsAvailable: Math.max(0, intoSeats - preview.into_subscribers_after),
  };
  saveMockLine(newInto, intoFillers);
  if (plan.deletesFrom) {
    deleteMockLine(from.lineId);
  } else {
    const fromSeats = MOCK_SEATS_BY_BUS[from.busType];
    const left = seatsTaken(from) - preview.moving_students;
    saveMockLine(
      {
        ...from,
        stops: staying.map((entry) => entry.stop),
        seatsAvailable: Math.max(0, fromSeats - left),
      },
      fromFillers,
    );
  }

  // Each demo account moved (and their guardians) hears where to wait now.
  for (const { userId, stopOrder } of movedAccounts) {
    const stop = newInto.stops[stopOrder - 1];
    if (!stop) continue;
    recordLineMove(userId, {
      moveId: `mv_${now.toString(36)}_${userId}`,
      at: now,
      fromCode: from.code,
      toLineId: into.lineId,
      toCode: into.code,
      toName: { ar: into.nameAr, en: into.nameEn },
      stopName: { ar: stop[1], en: stop[2] },
      pickupTime: stop[0],
    });
  }

  const count = preview.moving_students;
  const stops = moving.size;
  recordAudit(
    account,
    AuditAction.LinesMerged,
    { ar: `خط ${from.code} ← خط ${into.code}`, en: `Line ${from.code} → line ${into.code}` },
    plan.deletesFrom
      ? {
          ar: `دمج كامل: ${stops} محطات و ${count} طالب من خط ${from.code} لخط ${into.code}، وخط ${from.code} اتمسح`,
          en: `Full merge: ${stops} stops and ${count} students from line ${from.code} to line ${into.code}; line ${from.code} deleted`,
        }
      : {
          ar: `دمج جزئي: ${stops} محطات و ${count} طالب من خط ${from.code} لخط ${into.code}`,
          en: `Partial merge: ${stops} stops and ${count} students from line ${from.code} to line ${into.code}`,
        },
  );
  return {
    into_line: toLineSummary(into, language),
    moved_students: count,
    moved_stops: stops,
    from_line_deleted: plan.deletesFrom,
  };
});
