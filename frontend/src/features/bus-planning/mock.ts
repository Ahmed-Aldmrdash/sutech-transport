import { requireMockActor, requireMockOffice } from "@/features/auth/mock-token";
import { fleetToday } from "@/features/event-buses/mock";
import { localized } from "@/features/lines/mock-builders";
import type { MockLineSource } from "@/features/lines/mock-lines";
import { allMockLines } from "@/features/lines/mock-lines-state";
import { type BusType, SEATS_BY_BUS_TYPE } from "@/features/lines/schema";
import { requireLine } from "@/features/ops-desk/mock-line-views";
import { mockRidersOf } from "@/features/crew/mock-state";
import { newMockId } from "@/features/subscriptions/mock-state";
import { MockHttpError, registerMock } from "@/lib/api/mock/mock-server";
import { Role } from "@/lib/auth/roles";
import {
  addLineBusEndpoint,
  createFleetRequestEndpoint,
  createSupervisorEndpoint,
  getFleetRequestEndpoint,
  getLineBusesEndpoint,
  getPlanningEndpoint,
  getTermSettingsEndpoint,
  listFleetRequestsEndpoint,
  listTermsEndpoint,
  listSupervisorsEndpoint,
  removeAssignmentEndpoint,
  replyFleetRequestEndpoint,
  reviewFleetUnitEndpoint,
  setBusPlanEndpoint,
  setStudentBusEndpoint,
  startTermEndpoint,
  submitFleetUnitEndpoint,
  updateAssignmentEndpoint,
  updateLineSettingsEndpoint,
  updateTermSettingsEndpoint,
} from "./api";
import { suggestMix, mixSeats, PLAN_TYPES } from "./mix";
import {
  ExpiryState,
  FleetRequestStatus,
  FleetUnitStatus,
  PlanningErrorCode,
  TermErrorCode,
  type BusCount,
  type FleetRequest,
  type FleetStep,
  type FleetUnit,
  type LineBuses,
  type PlanningLine,
  type Supervisors,
  type TermItem,
  type TermSettings,
} from "./schema";

/**
 * The browser's stand-in for "bookings decide buses": the same rules as the server (students
 * fill buses in booking order, a shared stop fills the first bus then the next; a supervisor
 * rides one bus; a driver drives one bus) on the mock lines, kept until the page reloads.
 */

const OFFICE = [Role.Transport];
const TRANSPORT_ONLY = [Role.Transport];
const FLEET_SIDES = [Role.Transport, Role.BusCompany];
const HTTP = { NotFound: 404, Conflict: 409, Unprocessable: 422, Forbidden: 403 };

function refuse(status: number, code: string, message = code): never {
  throw new MockHttpError(status, code, message);
}

const term = {
  term_id: "term_fall_2026",
  name: "Fall 2026",
  starts_on: "2026-09-19",
  ends_on: "2027-01-28",
  fee_piasters: 1_500_000,
  bus_details_from: null as string | null,
};

const todayIso = () => new Date(Date.now() + 2 * 3_600_000).toISOString().slice(0, 10);

function termSettings(): TermSettings {
  const visible = term.bus_details_from === null || todayIso() >= term.bus_details_from;
  return { ...term, bus_details_visible: visible };
}

interface MockAssignment {
  assignment_id: string;
  line_id: string;
  bus_id: string;
  plate: string;
  bus_type: BusType;
  driver: { driver_id: string; name: string; phone: string } | null;
  supervisor_ids: string[];
  stop_ids: string[] | null;
}

interface MockSupervisor {
  user_id: string;
  identifier: string;
  nameAr: string;
  nameEn: string;
  phone: string;
}

const supervisorsState: MockSupervisor[] = [
  {
    user_id: "usr_sup_1001",
    identifier: "SUP-1001",
    nameAr: "هالة فوزي",
    nameEn: "Hala Fawzy",
    phone: "01000005001",
  },
  {
    user_id: "usr_sup_1002",
    identifier: "SUP-1002",
    nameAr: "شريف عادل",
    nameEn: "Sherif Adel",
    phone: "01000005002",
  },
];

const plans = new Map<string, BusCount[] | null>();
const seatsOf = new Map<string, number>();
const manual = new Map<string, string>();
let assignments: MockAssignment[] | null = null;

const stopId = (line: MockLineSource, order: number) => `${line.lineId}_s${String(order)}`;

/** One bus per line to start with: the line's own bus and driver. */
function allAssignments(): MockAssignment[] {
  assignments ??= allMockLines()
    .filter((line) => line.plate !== "")
    .map((line) => ({
      assignment_id: `as_${line.lineId}`,
      line_id: line.lineId,
      bus_id: `bus_${line.lineId}`,
      plate: line.plate,
      bus_type: line.busType,
      driver: {
        driver_id: `drv_${line.lineId}`,
        name: line.driver.nameAr,
        phone: line.driver.phone,
      },
      supervisor_ids: line.code === "7" ? ["usr_sup_1001"] : [],
      stop_ids: null,
    }));
  return assignments;
}

const busesOf = (lineId: string) => allAssignments().filter((a) => a.line_id === lineId);

function lineSeats(line: MockLineSource): number {
  return seatsOf.get(line.lineId) ?? line.totalSeats ?? SEATS_BY_BUS_TYPE[line.busType];
}

interface Booked {
  subscriptionId: string;
  studentId: string;
  name: string;
  identifier: string;
  stopOrder: number;
}

function bookedOf(line: MockLineSource, language: string): Booked[] {
  return mockRidersOf(line).map((rider) => ({
    subscriptionId: `sub_${rider.studentId}`,
    studentId: rider.studentId,
    name: localized(language, rider.nameAr, rider.nameEn),
    identifier: rider.identifier,
    stopOrder: rider.stopOrder,
  }));
}

function place(line: MockLineSource, booked: Booked[]): Map<string, string | null> {
  const buses = busesOf(line.lineId);
  const used = new Map(buses.map((a) => [a.assignment_id, 0]));
  const out = new Map<string, string | null>();
  for (const b of booked) {
    const chosen = manual.get(b.subscriptionId);
    if (chosen && used.has(chosen)) {
      out.set(b.subscriptionId, chosen);
      used.set(chosen, (used.get(chosen) ?? 0) + 1);
    }
  }
  for (const b of booked) {
    if (out.has(b.subscriptionId)) continue;
    const stop = stopId(line, b.stopOrder);
    const serving = buses.filter((a) => a.stop_ids === null || a.stop_ids.includes(stop));
    const pool = serving.length > 0 ? serving : buses;
    const free = pool.find((a) => (used.get(a.assignment_id) ?? 0) < SEATS_BY_BUS_TYPE[a.bus_type]);
    const chosen = free ?? pool[0];
    out.set(b.subscriptionId, chosen?.assignment_id ?? null);
    if (chosen) used.set(chosen.assignment_id, (used.get(chosen.assignment_id) ?? 0) + 1);
  }
  return out;
}

function supervisorOut(id: string, language: string) {
  const s = supervisorsState.find((item) => item.user_id === id);
  return s
    ? [
        {
          user_id: s.user_id,
          identifier: s.identifier,
          name: localized(language, s.nameAr, s.nameEn),
          phone: s.phone,
        },
      ]
    : [];
}

function lineBuses(
  line: MockLineSource,
  language: string,
  extra: Partial<LineBuses> = {},
): LineBuses {
  const booked = bookedOf(line, language);
  const placed = place(line, booked);
  const buses = busesOf(line.lineId).map((a, index) => {
    const riders = [...placed.values()].filter((v) => v === a.assignment_id).length;
    const seats = SEATS_BY_BUS_TYPE[a.bus_type];
    return {
      assignment_id: a.assignment_id,
      number: index + 1,
      bus: {
        bus_id: a.bus_id,
        plate: a.plate,
        bus_type: a.bus_type,
        seats,
        inspection: ExpiryState.Ok,
      },
      driver: a.driver ? { ...a.driver, license: ExpiryState.Ok } : null,
      supervisors: a.supervisor_ids.flatMap((id) => supervisorOut(id, language)),
      stop_ids: a.stop_ids,
      riders,
      over_capacity: riders > seats,
    };
  });
  const busSeats = buses.reduce((total, b) => total + b.bus.seats, 0);
  return {
    line: {
      line_id: line.lineId,
      code: line.code,
      name: localized(language, line.nameAr, line.nameEn),
    },
    seats: lineSeats(line),
    booked: booked.length,
    bus_seats: busSeats,
    leftover_seats: busSeats - booked.length,
    stops: line.stops.map(([time, nameAr, nameEn], index) => ({
      stop_id: stopId(line, index + 1),
      order: index + 1,
      name: localized(language, nameAr, nameEn),
      pickup_time: time,
      booked: booked.filter((b) => b.stopOrder === index + 1).length,
    })),
    buses,
    students: booked.map((b) => {
      const stop = line.stops[b.stopOrder - 1];
      return {
        subscription_id: b.subscriptionId,
        student_id: b.studentId,
        name: b.name,
        identifier: b.identifier,
        status: "active",
        stop_id: stopId(line, b.stopOrder),
        stop_name: stop ? localized(language, stop[1], stop[2]) : "",
        stop_order: b.stopOrder,
        pickup_time: stop?.[0] ?? null,
        assignment_id: placed.get(b.subscriptionId) ?? null,
        manual: manual.has(b.subscriptionId),
      };
    }),
    unplaced: [...placed.values()].filter((v) => v === null).length,
    ...extra,
  };
}

function busTaken(busId: string, except?: string) {
  const other = allAssignments().find((a) => a.bus_id === busId && a.assignment_id !== except);
  if (other) refuse(HTTP.Conflict, PlanningErrorCode.BusOnAnotherLine);
}

function supervisorsFree(ids: readonly string[], except?: string) {
  for (const id of ids) {
    if (!supervisorsState.some((s) => s.user_id === id)) {
      refuse(HTTP.Unprocessable, PlanningErrorCode.NotASupervisor);
    }
    const other = allAssignments().find(
      (a) => a.assignment_id !== except && a.supervisor_ids.includes(id),
    );
    if (other) refuse(HTTP.Conflict, PlanningErrorCode.SupervisorOnAnotherBus);
  }
}

function fleetBus(busId: string, language: string) {
  const bus = fleetToday(Date.now(), language).items.find((item) => item.bus_id === busId);
  if (!bus) refuse(HTTP.NotFound, "BUS_NOT_FOUND");
  return bus;
}

function driverById(driverId: string, language: string) {
  const fleet = fleetToday(Date.now(), language);
  const all = [...fleet.items.flatMap((b) => (b.driver ? [b.driver] : [])), ...fleet.spare_drivers];
  const found = all.find((d) => d.driver_id === driverId);
  if (found) return { driver_id: found.driver_id, name: found.name_ar, phone: found.phone };
  const onLine = allAssignments().find((a) => a.driver?.driver_id === driverId)?.driver;
  if (!onLine) refuse(HTTP.NotFound, "DRIVER_NOT_FOUND");
  return onLine;
}

/** A driver drives one bus: taking him onto this one takes him off the other. */
function releaseDriver(driverId: string, keep: string): string | null {
  let left: string | null = null;
  for (const a of allAssignments()) {
    if (a.assignment_id !== keep && a.driver?.driver_id === driverId) {
      a.driver = null;
      left = allMockLines().find((line) => line.lineId === a.line_id)?.code ?? null;
    }
  }
  return left;
}

const SEASON_NAME = { fall: "Fall", spring: "Spring", summer: "Summer" } as const;
const SEASON_AR = { Fall: "خريف", Spring: "ربيع", Summer: "صيفي" } as const;
const pastTerms: TermItem[] = [];

function termLabel(name: string, language: string): string {
  const [season = "", year = ""] = name.split(" ");
  const ar = SEASON_AR[season as keyof typeof SEASON_AR];
  return language === "ar" && ar ? `فصل ${ar} ${year}` : `${name} term`;
}

function currentTermItem(language: string): TermItem {
  return {
    term_id: term.term_id,
    name: term.name,
    label: termLabel(term.name, language),
    starts_on: term.starts_on,
    ends_on: term.ends_on,
    is_current: true,
    fee_piasters: term.fee_piasters,
    riders: 12,
    active_riders: 12,
    booking_opened_at: null,
    booking_closes_at: null,
  };
}

registerMock(listTermsEndpoint, (_input, { token, language }) => {
  requireMockOffice(token, OFFICE);
  return {
    items: [
      currentTermItem(language),
      ...pastTerms.map((item) => ({ ...item, label: termLabel(item.name, language) })),
    ],
  };
});

registerMock(startTermEndpoint, ({ body }, { token, language }) => {
  requireMockActor(token, TRANSPORT_ONLY);
  const name = `${SEASON_NAME[body.season]} ${body.year}`;
  if (body.ends_on <= body.starts_on || body.starts_on <= term.starts_on) {
    refuse(HTTP.Unprocessable, TermErrorCode.DatesInvalid);
  }
  if (name === term.name || pastTerms.some((item) => item.name === name)) {
    refuse(HTTP.Conflict, TermErrorCode.Exists);
  }
  const closed = currentTermItem(language).active_riders;
  pastTerms.unshift({ ...currentTermItem(language), is_current: false, active_riders: 0 });
  Object.assign(term, {
    term_id: newMockId("term"),
    name,
    starts_on: body.starts_on,
    ends_on: body.ends_on,
    fee_piasters: body.fee_piasters ?? term.fee_piasters,
    bus_details_from: body.bus_details_from ?? null,
  });
  return {
    term_id: term.term_id,
    name,
    label: termLabel(name, language),
    closed_bookings: closed,
    riders_notified: closed,
  };
});

registerMock(getTermSettingsEndpoint, (_input, { token }) => {
  requireMockOffice(token, OFFICE);
  return termSettings();
});

registerMock(updateTermSettingsEndpoint, ({ body }, { token }) => {
  requireMockActor(token, TRANSPORT_ONLY);
  if (body.fee_piasters !== undefined) term.fee_piasters = body.fee_piasters;
  if (body.bus_details_from !== undefined) term.bus_details_from = body.bus_details_from;
  return termSettings();
});

registerMock(updateLineSettingsEndpoint, ({ params, body }, { token, language }) => {
  requireMockActor(token, TRANSPORT_ONLY);
  const line = requireLine(params.line_id);
  const booked = bookedOf(line, language).length;
  if (body.total_seats !== undefined) {
    if (body.total_seats < booked) refuse(HTTP.Unprocessable, PlanningErrorCode.SeatsBelowBooked);
    seatsOf.set(line.lineId, body.total_seats);
  }
  return {
    line_id: line.lineId,
    code: line.code,
    seats_total: lineSeats(line),
    return_departure_time: body.return_departure_time ?? "16:30",
  };
});

registerMock(getLineBusesEndpoint, ({ params }, { token, language }) => {
  requireMockOffice(token, OFFICE);
  return lineBuses(requireLine(params.line_id), language);
});

registerMock(addLineBusEndpoint, ({ params, body }, { token, language }) => {
  requireMockActor(token, TRANSPORT_ONLY);
  const line = requireLine(params.line_id);
  const bus = fleetBus(body.bus_id, language);
  busTaken(body.bus_id);
  const supervisors = body.supervisor_ids ?? [];
  supervisorsFree(supervisors);
  const id = newMockId("as");
  const driverId = body.driver_id ?? bus.driver?.driver_id;
  const driver = driverId ? driverById(driverId, language) : null;
  const moved = driverId ? releaseDriver(driverId, id) : null;
  allAssignments().push({
    assignment_id: id,
    line_id: line.lineId,
    bus_id: bus.bus_id,
    plate: bus.plate,
    bus_type: bus.bus_type,
    driver,
    supervisor_ids: supervisors,
    stop_ids: body.stop_ids ?? null,
  });
  return lineBuses(line, language, { notified: 0, driver_moved_from: moved });
});

registerMock(updateAssignmentEndpoint, ({ params, body }, { token, language }) => {
  requireMockActor(token, TRANSPORT_ONLY);
  const a = allAssignments().find((item) => item.assignment_id === params.assignment_id);
  if (!a) refuse(HTTP.NotFound, "ASSIGNMENT_NOT_FOUND");
  const before = lineBuses(requireLine(a.line_id), language);
  if (body.bus_id && body.bus_id !== a.bus_id) {
    busTaken(body.bus_id, a.assignment_id);
    const bus = fleetBus(body.bus_id, language);
    Object.assign(a, { bus_id: bus.bus_id, plate: bus.plate, bus_type: bus.bus_type });
  }
  if (body.supervisor_ids) {
    supervisorsFree(body.supervisor_ids, a.assignment_id);
    a.supervisor_ids = body.supervisor_ids;
  }
  let moved: string | null = null;
  if (body.driver_id !== undefined) {
    a.driver = body.driver_id ? driverById(body.driver_id, language) : null;
    if (body.driver_id) moved = releaseDriver(body.driver_id, a.assignment_id);
  }
  if (body.line_id && body.line_id !== a.line_id) {
    requireLine(body.line_id);
    a.line_id = body.line_id;
    a.stop_ids = null;
  }
  if (body.stop_ids !== undefined) a.stop_ids = body.stop_ids;
  const after = lineBuses(requireLine(a.line_id), language);
  const plateOf = (view: LineBuses, assignmentId: string | null) =>
    view.buses.find((b) => b.assignment_id === assignmentId);
  const notified = termSettings().bus_details_visible
    ? after.students.filter((s) => {
        const old = before.students.find((o) => o.subscription_id === s.subscription_id);
        const was = plateOf(before, old?.assignment_id ?? null);
        const now = plateOf(after, s.assignment_id);
        return (
          was?.bus?.plate !== now?.bus?.plate || was?.driver?.driver_id !== now?.driver?.driver_id
        );
      }).length
    : 0;
  return { ...after, notified, driver_moved_from: moved };
});

registerMock(removeAssignmentEndpoint, ({ params }, { token, language }) => {
  requireMockActor(token, TRANSPORT_ONLY);
  const list = allAssignments();
  const index = list.findIndex((item) => item.assignment_id === params.assignment_id);
  const a = list[index];
  if (!a) refuse(HTTP.NotFound, "ASSIGNMENT_NOT_FOUND");
  list.splice(index, 1);
  for (const [sub, chosen] of manual) if (chosen === a.assignment_id) manual.delete(sub);
  return lineBuses(requireLine(a.line_id), language, { notified: 0 });
});

registerMock(setStudentBusEndpoint, ({ params, body }, { token, language }) => {
  requireMockActor(token, TRANSPORT_ONLY);
  const line = allMockLines().find((item) =>
    bookedOf(item, language).some((b) => b.subscriptionId === params.subscription_id),
  );
  if (!line) refuse(HTTP.NotFound, "SUBSCRIPTION_NOT_FOUND");
  if (body.assignment_id === null) manual.delete(params.subscription_id);
  else {
    if (!busesOf(line.lineId).some((a) => a.assignment_id === body.assignment_id)) {
      refuse(HTTP.Unprocessable, PlanningErrorCode.BusNotOnLine);
    }
    manual.set(params.subscription_id, body.assignment_id);
  }
  return lineBuses(line, language);
});

function planningLine(line: MockLineSource, language: string): PlanningLine {
  const booked = bookedOf(line, language);
  const suggested = suggestMix(booked.length);
  const plan = plans.get(line.lineId) ?? null;
  const chosen = plan ?? suggested;
  return {
    line: {
      line_id: line.lineId,
      code: line.code,
      name: localized(language, line.nameAr, line.nameEn),
    },
    seats: lineSeats(line),
    booked: booked.length,
    seats_left: Math.max(lineSeats(line) - booked.length, 0),
    by_stop: line.stops.map(([, nameAr, nameEn], index) => ({
      stop_id: stopId(line, index + 1),
      order: index + 1,
      name: localized(language, nameAr, nameEn),
      booked: booked.filter((b) => b.stopOrder === index + 1).length,
    })),
    suggested,
    suggested_seats: mixSeats(suggested),
    plan,
    plan_seats: mixSeats(chosen),
    leftover_seats: mixSeats(chosen) - booked.length,
    buses_now: busesOf(line.lineId).length,
  };
}

registerMock(getPlanningEndpoint, (_input, { token, language }) => {
  requireMockOffice(token, OFFICE);
  const lines = allMockLines().map((line) => planningLine(line, language));
  const totals = new Map<BusType, number>();
  for (const line of lines) {
    for (const item of line.plan ?? line.suggested) {
      totals.set(item.bus_type, (totals.get(item.bus_type) ?? 0) + item.count);
    }
  }
  const byType = PLAN_TYPES.flatMap((type) => {
    const n = totals.get(type) ?? 0;
    return n ? [{ bus_type: type, count: n }] : [];
  });
  return {
    lines,
    totals: {
      booked: lines.reduce((t, l) => t + l.booked, 0),
      seats: lines.reduce((t, l) => t + l.seats, 0),
      by_type: byType,
      bus_seats: mixSeats(byType),
    },
  };
});

registerMock(setBusPlanEndpoint, ({ params, body }, { token, language }) => {
  requireMockActor(token, TRANSPORT_ONLY);
  const line = requireLine(params.line_id);
  plans.set(line.lineId, body.items ? body.items.filter((i) => i.count > 0) : null);
  return planningLine(line, language);
});

function supervisorsOut(language: string): Supervisors {
  return {
    items: supervisorsState.map((s) => {
      const on = allAssignments().find((a) => a.supervisor_ids.includes(s.user_id));
      const line = on ? allMockLines().find((l) => l.lineId === on.line_id) : undefined;
      return {
        user_id: s.user_id,
        identifier: s.identifier,
        name: localized(language, s.nameAr, s.nameEn),
        phone: s.phone,
        on_bus: on
          ? { assignment_id: on.assignment_id, line_code: line?.code ?? "", plate: on.plate }
          : null,
      };
    }),
  };
}

registerMock(listSupervisorsEndpoint, (_input, { token, language }) => {
  requireMockOffice(token, OFFICE);
  return supervisorsOut(language);
});

registerMock(createSupervisorEndpoint, ({ body }, { token, language }) => {
  requireMockActor(token, TRANSPORT_ONLY);
  if (supervisorsState.some((s) => s.phone === body.phone))
    refuse(HTTP.Conflict, PlanningErrorCode.PhoneTaken);
  const n = 1001 + supervisorsState.length;
  supervisorsState.push({
    user_id: newMockId("usr_sup"),
    identifier: `SUP-${String(n)}`,
    nameAr: body.name_ar,
    nameEn: body.name_en ?? body.name_ar,
    phone: body.phone,
  });
  return supervisorsOut(language);
});

// ---- Abu El Hol's bus request ----
interface MockFleetRequest {
  request_id: string;
  reference: string;
  status: FleetRequest["status"];
  items: BusCount[];
  needed_by: string | null;
  note: string | null;
  history: FleetStep[];
  created_at: string;
  units: FleetUnit[];
}
const fleetRequests: MockFleetRequest[] = [];

const sideOf = (role: Role) => (role === Role.BusCompany ? "company" : "office");

function requestOut(req: MockFleetRequest, role: Role): FleetRequest {
  const waitingOn =
    req.status === FleetRequestStatus.WaitingCompany
      ? "company"
      : req.status === FleetRequestStatus.WaitingOffice
        ? "office"
        : null;
  const offered = (type: BusType) =>
    req.units.filter((u) => u.bus_type === type && u.status !== FleetUnitStatus.Rejected).length;
  return {
    ...req,
    your_turn: waitingOn === sideOf(role) && role !== Role.SuperAdmin,
    units: req.units,
    units_needed:
      req.status === FleetRequestStatus.Agreed
        ? req.items.map((i) => ({ ...i, offered: offered(i.bus_type) }))
        : [],
  };
}

function requireRequest(id: string): MockFleetRequest {
  const req = fleetRequests.find((item) => item.request_id === id);
  if (!req) refuse(HTTP.NotFound, "FLEET_REQUEST_NOT_FOUND");
  return req;
}

function step(
  name: string,
  role: Role,
  action: FleetStep["action"],
  items: BusCount[] | null,
  note?: string,
): FleetStep {
  return {
    by: sideOf(role),
    action,
    items,
    note: note ?? null,
    by_name: name,
    at: new Date().toISOString(),
  };
}

const cleanItems = (items: readonly BusCount[]) => {
  const out = PLAN_TYPES.flatMap((type) => {
    const n = items.filter((i) => i.bus_type === type).reduce((t, i) => t + i.count, 0);
    return n ? [{ bus_type: type, count: n }] : [];
  });
  if (out.length === 0) refuse(HTTP.Unprocessable, PlanningErrorCode.NoBusesAsked);
  return out;
};

registerMock(listFleetRequestsEndpoint, (_input, { token }) => {
  const account = requireMockOffice(token, FLEET_SIDES);
  return {
    items: fleetRequests.map((req) => {
      const out = requestOut(req, account.user.role);
      return {
        request_id: out.request_id,
        reference: out.reference,
        status: out.status,
        items: out.items,
        needed_by: out.needed_by,
        created_at: out.created_at,
        your_turn: out.your_turn,
        units_waiting_review: req.units.filter((u) => u.status === FleetUnitStatus.Submitted)
          .length,
      };
    }),
  };
});

registerMock(createFleetRequestEndpoint, ({ body }, { token }) => {
  const account = requireMockActor(token, TRANSPORT_ONLY);
  const items = cleanItems(body.items);
  const req: MockFleetRequest = {
    request_id: newMockId("flt"),
    reference: `FLT-2027-${String(fleetRequests.length + 1).padStart(4, "0")}`,
    status: FleetRequestStatus.WaitingCompany,
    items,
    needed_by: body.needed_by ?? null,
    note: body.note ?? null,
    history: [step(account.user.name, account.user.role, "sent", items, body.note)],
    created_at: new Date().toISOString(),
    units: [],
  };
  fleetRequests.unshift(req);
  return requestOut(req, account.user.role);
});

registerMock(getFleetRequestEndpoint, ({ params }, { token }) => {
  const account = requireMockOffice(token, FLEET_SIDES);
  return requestOut(requireRequest(params.request_id), account.user.role);
});

registerMock(replyFleetRequestEndpoint, ({ params, body }, { token }) => {
  const account = requireMockActor(token, FLEET_SIDES);
  const req = requireRequest(params.request_id);
  const side = sideOf(account.user.role);
  if (req.status === FleetRequestStatus.Agreed || req.status === FleetRequestStatus.Cancelled) {
    refuse(HTTP.Conflict, PlanningErrorCode.FleetRequestClosed);
  }
  const waitingOn = req.status === FleetRequestStatus.WaitingCompany ? "company" : "office";
  if (body.action === "cancel") {
    if (side !== "office") refuse(HTTP.Forbidden, "FORBIDDEN");
    req.status = FleetRequestStatus.Cancelled;
  } else if (body.action === "accept") {
    if (side !== waitingOn) refuse(HTTP.Conflict, PlanningErrorCode.NotYourTurn);
    req.status = FleetRequestStatus.Agreed;
  } else {
    if (side === "company" && waitingOn !== "company")
      refuse(HTTP.Conflict, PlanningErrorCode.NotYourTurn);
    req.items = cleanItems(body.items ?? []);
    req.status =
      side === "company" ? FleetRequestStatus.WaitingOffice : FleetRequestStatus.WaitingCompany;
  }
  req.history.push(
    step(
      account.user.name,
      account.user.role,
      body.action,
      body.action === "counter" ? req.items : null,
      body.note,
    ),
  );
  return requestOut(req, account.user.role);
});

const SAMPLE_PHOTO = "/api/v1/files/sample-driver.png";

registerMock(submitFleetUnitEndpoint, ({ params, body }, { token }) => {
  const account = requireMockActor(token, [Role.BusCompany]);
  const req = requireRequest(params.request_id);
  if (req.status !== FleetRequestStatus.Agreed)
    refuse(HTTP.Conflict, PlanningErrorCode.FleetRequestNotAgreed);
  const agreed = req.items.find((i) => i.bus_type === body.bus_type)?.count ?? 0;
  const offered = req.units.filter(
    (u) => u.bus_type === body.bus_type && u.status !== FleetUnitStatus.Rejected,
  ).length;
  if (offered >= agreed) refuse(HTTP.Conflict, PlanningErrorCode.EnoughBusesOfType);
  if (req.units.some((u) => u.plate === body.plate && u.status !== FleetUnitStatus.Rejected)) {
    refuse(HTTP.Conflict, PlanningErrorCode.PlateTaken);
  }
  const inTerm = (date: string) =>
    date < todayIso()
      ? ExpiryState.Expired
      : date <= term.ends_on
        ? ExpiryState.ExpiresInTerm
        : ExpiryState.Ok;
  req.units.push({
    unit_id: newMockId("unit"),
    bus_type: body.bus_type,
    plate: body.plate,
    inspection_expires_on: body.inspection_expires_on,
    inspection: inTerm(body.inspection_expires_on),
    bus_license_photo_url: SAMPLE_PHOTO,
    bus_photo_url: SAMPLE_PHOTO,
    driver: {
      name_ar: body.driver_name_ar,
      name_en: body.driver_name_en ?? null,
      phone: body.driver_phone,
      national_id: body.driver_national_id,
      license_number: body.driver_license_number ?? null,
      license_expires_on: body.driver_license_expires_on,
      license: inTerm(body.driver_license_expires_on),
      photo_url: SAMPLE_PHOTO,
      license_photo_url: SAMPLE_PHOTO,
    },
    status: FleetUnitStatus.Submitted,
    rejection_reason: null,
    replaces_unit_id: body.replaces_unit_id ?? null,
    bus_id: null,
    submitted_at: new Date().toISOString(),
    reviewed_at: null,
  });
  return requestOut(req, account.user.role);
});

registerMock(reviewFleetUnitEndpoint, ({ params, body }, { token }) => {
  const account = requireMockActor(token, TRANSPORT_ONLY);
  const req = fleetRequests.find((r) => r.units.some((u) => u.unit_id === params.unit_id));
  const unit = req?.units.find((u) => u.unit_id === params.unit_id);
  if (!req || !unit) refuse(HTTP.NotFound, "FLEET_UNIT_NOT_FOUND");
  if (unit.status !== FleetUnitStatus.Submitted)
    refuse(HTTP.Conflict, PlanningErrorCode.AlreadyReviewed);
  if (body.decision === "reject") {
    if (!body.reason?.trim()) refuse(HTTP.Unprocessable, PlanningErrorCode.ReasonRequired);
    unit.status = FleetUnitStatus.Rejected;
    unit.rejection_reason = body.reason.trim();
  } else {
    unit.status = FleetUnitStatus.Approved;
    unit.bus_id = newMockId("bus");
  }
  unit.reviewed_at = new Date().toISOString();
  return requestOut(req, account.user.role);
});
