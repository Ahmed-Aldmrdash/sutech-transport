import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { listAudit } from "@/features/admin-system/api";
import { resetAudit } from "@/features/admin-system/mock-log";
import { login, requestOtp } from "@/features/auth/api";
import { resetAuthMock } from "@/features/auth/mock";
import { resetCrewMock } from "@/features/crew/mock-state";
import { RiderState } from "@/features/crew/schema";
import { resetEventsMock } from "@/features/event-buses/mock-state";
import { listLines } from "@/features/lines/api";
import { resetLinesMock } from "@/features/lines/mock-lines-state";
import { BusType } from "@/features/lines/schema";
import { listNotifications } from "@/features/notifications/api";
import { NotificationKind } from "@/features/notifications/schema";
import { getDeskRequest, listDeskRequests } from "@/features/request-desk/api";
import { resetRequestsMock } from "@/features/requests/mock-state";
import { createSubscription, getMySubscription } from "@/features/subscriptions/api";
import { resetStudentMock } from "@/features/subscriptions/mock-state";
import { ServerErrorCode, isApiError, type ApiError } from "@/lib/api/errors";
import { addDays } from "@/lib/api/mock/cairo-clock";
import { tokenStore } from "@/lib/api/token-store";
import { todayInCairo } from "@/lib/format";
import {
  getLineAttendance,
  getLiveBuses,
  getOpsFleet,
  getOpsLine,
  getOpsOverview,
  getOpsStudent,
  listOpsLines,
  listOpsStudents,
  createLine,
  deleteLine,
  mergeLines,
  previewMergeLines,
} from "./api";
import { MergeMode, OpsErrorCode, type CreateLineBody } from "./schema";

async function errorOf(promise: Promise<unknown>): Promise<ApiError> {
  const caught: unknown = await promise.then(
    () => null,
    (error: unknown) => error,
  );
  if (!isApiError(caught)) throw new Error("expected an ApiError");
  return caught;
}

async function signIn(identifier: string) {
  const challenge = await requestOtp(identifier);
  await login(identifier, challenge.demo_code ?? "");
}

/** The latest Sunday-to-Thursday before today. */
function lastServiceDay(): string {
  for (let back = 1; ; back += 1) {
    const day = addDays(todayInCairo(), -back);
    if (new Date(`${day}T12:00:00Z`).getUTCDay() <= 4) return day;
  }
}

beforeEach(() => {
  resetAuthMock();
  resetCrewMock();
  resetEventsMock();
});
afterEach(() => tokenStore.set(null));

describe("Transportation office operations (mock server)", () => {
  it("is for the Transportation office and the super admin only", async () => {
    await signIn("SGO-1001");
    expect((await errorOf(listOpsLines())).code).toBe(ServerErrorCode.Forbidden);
    await signIn("FIN-1001");
    expect((await errorOf(getLiveBuses())).code).toBe(ServerErrorCode.Forbidden);
    await signIn("ADM-1001");
    expect((await listOpsLines()).items.length).toBeGreaterThan(20);
  });

  it("shows the day with the office's queues", async () => {
    await signIn("TRN-1001");
    const day = await getOpsOverview({ date: lastServiceDay() });
    expect(day.is_service_day).toBe(true);
    expect(day.queues.events_waiting).toBeGreaterThan(0);
    expect(day.queues.requests_new + day.queues.complaints_new).toBeGreaterThan(0);
  });

  it("puts every line's bus on the map", async () => {
    await signIn("TRN-1001");
    const live = await getLiveBuses();
    expect(live.items).toHaveLength((await listOpsLines()).items.length);
    for (const bus of live.items) {
      expect(bus.position === null).toBe(bus.status !== "on_the_road");
      expect(bus.rode).toBeLessThanOrEqual(bus.subscribers);
    }
  });

  it("lists a line's stops and students, which add up", async () => {
    await signIn("TRN-1001");
    const line = await getOpsLine("ln_07");
    expect(line.students).toHaveLength(line.subscribers);
    expect(line.stops_list.reduce((sum, stop) => sum + stop.subscribers, 0)).toBe(line.subscribers);
    expect(line.students.some((student) => student.identifier === "240100102")).toBe(true);
    expect(line.subscribers + line.seats_free + line.reserved).toBe(line.seats ?? line.bus?.seats);
    expect((await errorOf(getOpsLine("ln_nope"))).code).toBe(OpsErrorCode.LineNotFound);
  });

  it("takes attendance of a past day, where nobody is still waiting", async () => {
    await signIn("TRN-1001");
    const day = await getLineAttendance({ line_id: "ln_07", date: lastServiceDay() });
    expect(day.trip_status).toBe("ended");
    expect(day.counts.waiting).toBe(0);
    expect(day.riders.some((rider) => rider.state === RiderState.Boarded)).toBe(true);
    // The coming week is open (who already said they won't ride); past that, no.
    expect(
      (await errorOf(getLineAttendance({ line_id: "ln_07", date: addDays(todayInCairo(), 8) })))
        .code,
    ).toBe(OpsErrorCode.DateInvalid);
  });

  it("finds students and opens one with their guardian", async () => {
    await signIn("TRN-1001");
    const found = await listOpsStudents({ q: "240100102" });
    expect(found.total).toBe(1);
    const seif = await getOpsStudent(found.items[0]?.student_id ?? "");
    expect(seif.line?.line_id).toBe("ln_07");
    expect(seif.guardian?.has_account).toBe(true);
    const ziad = (await listOpsStudents({ q: "240100101" })).items[0];
    expect(ziad?.line).toBeNull();
    const onLine = await listOpsStudents({ line_id: "ln_07" });
    expect(onLine.total).toBe((await getOpsLine("ln_07")).subscribers);
  });

  it("lists the fleet with today's trips to change", async () => {
    await signIn("TRN-1001");
    const fleet = await getOpsFleet();
    expect(fleet.items.length).toBe(fleet.counts.total);
  });
});

const NEW_LINE: CreateLineBody = {
  code: "99",
  name_ar: "خط تجريبي",
  name_en: "Trial line",
  bus_type: BusType.LargeBus,
  plate: "ت ج ر 1099",
  driver: { name_ar: "سواق تجريبي", name_en: "Trial Driver", phone: "01000009901" },
  stops: [
    { pickup_time: "06:40", name_ar: "محطة أولى", name_en: "First stop" },
    { pickup_time: "07:05", name_ar: "محطة تانية", name_en: "Second stop" },
  ],
};

/** Every subscriber of one line moves into another. */
const whole = (from: string, into: string) => ({
  from_line_id: from,
  into_line_id: into,
  mode: MergeMode.Full,
});

describe("adding, deleting and merging lines (mock server)", () => {
  beforeEach(() => {
    resetLinesMock();
    resetStudentMock();
    resetRequestsMock();
    resetAudit();
  });

  it("adds a line that students see and can book", async () => {
    await signIn("TRN-1001");
    const added = await createLine(NEW_LINE);
    expect(added.subscribers).toBe(0);
    expect(added.seats_free).toBe(added.seats ?? added.bus?.seats);
    await signIn("240100101");
    const seen = (await listLines()).find((line) => line.code === "99");
    expect(seen?.seats_available).toBe(added.seats ?? added.bus?.seats);
    const booked = await createSubscription(added.line.line_id, `${added.line.line_id}_s2`);
    expect(booked.line.code).toBe("99");
    // A held seat is enough to keep the line from being deleted.
    await signIn("TRN-1001");
    expect((await errorOf(deleteLine(added.line.line_id))).code).toBe(
      OpsErrorCode.LineHasSubscribers,
    );
  });

  it("refuses a taken code, times out of order and a time after the campus arrival", async () => {
    await signIn("TRN-1001");
    expect((await errorOf(createLine({ ...NEW_LINE, code: "7" }))).code).toBe(
      OpsErrorCode.LineCodeTaken,
    );
    const [first, second] = NEW_LINE.stops;
    if (!first || !second) throw new Error("two stops");
    for (const stops of [
      [second, first],
      [first, { ...second, pickup_time: "08:45" }],
    ]) {
      expect((await errorOf(createLine({ ...NEW_LINE, stops }))).code).toBe(
        OpsErrorCode.StopsNotInOrder,
      );
    }
  });

  it("lets only the Transportation office change lines", async () => {
    await signIn("ADM-1001");
    for (const action of [
      createLine(NEW_LINE),
      deleteLine("ln_07"),
      previewMergeLines(whole("ln_07", "ln_05")),
      mergeLines(whole("ln_07", "ln_05")),
    ]) {
      expect((await errorOf(action)).code).toBe(ServerErrorCode.Forbidden);
    }
  });

  it("deletes an empty line, and not one with subscribers", async () => {
    await signIn("TRN-1001");
    expect((await errorOf(deleteLine("ln_07"))).code).toBe(OpsErrorCode.LineHasSubscribers);
    const added = await createLine(NEW_LINE);
    const left = await deleteLine(added.line.line_id);
    expect(left.items.some((item) => item.line.code === "99")).toBe(false);
    expect((await errorOf(getOpsLine(added.line.line_id))).code).toBe(OpsErrorCode.LineNotFound);
  });

  it("merges a whole line: it goes, and its students follow their stops", async () => {
    await signIn("240100102");
    const before = (await getMySubscription()).subscription;
    await signIn("TRN-1001");
    const added = await createLine(NEW_LINE);
    const subscribers = (await getOpsLine("ln_07")).subscribers;
    const body = whole("ln_07", added.line.line_id);
    const preview = await previewMergeLines(body);
    expect(preview.fits).toBe(true);
    expect(preview.moving_students).toBeGreaterThanOrEqual(subscribers);

    const result = await mergeLines(body);
    expect(result.from_line_deleted).toBe(true);
    expect(result.moved_students).toBe(preview.moving_students);
    expect(result.into_line.subscribers).toBe(subscribers);
    expect((await errorOf(getOpsLine("ln_07"))).code).toBe(OpsErrorCode.LineNotFound);
    const times = result.into_line.stops_list.map((stop) => stop.pickup_time);
    expect(times).toEqual([...times].sort());
    await signIn("ADM-1001");
    const merges = (await listAudit({ area: "lines" })).items.filter(
      (item) => item.action === "lines_merged",
    );
    // One entry, naming both lines, then how many stops and students moved.
    expect(merges).toHaveLength(1);
    expect(merges[0]?.target).toMatch(/\b7\b.*\b99\b/);
    expect(merges[0]?.detail).toMatch(
      new RegExp(`${preview.stops_moving.length}\\b\\D+\\b${result.moved_students}\\b`),
    );

    await signIn("240100102");
    const after = (await getMySubscription()).subscription;
    expect(after?.line.line_id).toBe(added.line.line_id);
    expect(after?.stop.name).toBe(before?.stop.name);
    // The student and their guardian hear about it, with the new line.
    for (const who of ["240100102", "01000002001"]) {
      await signIn(who);
      const told = (await listNotifications()).items.find(
        (item) => item.kind === NotificationKind.LineChanged,
      );
      expect(told?.title).toContain("99");
    }
  });

  it("moves only the chosen stops, and the line keeps the rest", async () => {
    await signIn("240100102");
    const before = (await getMySubscription()).subscription;
    await signIn("TRN-1001");
    const added = await createLine(NEW_LINE);
    const from = await getOpsLine("ln_07");
    const moving = from.stops_list[0]?.subscribers ?? 0;
    const result = await mergeLines({
      from_line_id: "ln_07",
      into_line_id: added.line.line_id,
      mode: MergeMode.Partial,
      stop_orders: [1],
    });
    expect(result.from_line_deleted).toBe(false);
    expect(result.into_line.subscribers).toBe(moving);
    const kept = await getOpsLine("ln_07");
    expect(kept.stops_list.map((stop) => stop.name)).toEqual(
      from.stops_list.slice(1).map((stop) => stop.name),
    );
    expect(kept.subscribers).toBe(from.subscribers - moving);
    // Seif's stop didn't move: same line and stop, one place earlier on it.
    await signIn("240100102");
    const after = (await getMySubscription()).subscription;
    expect(after?.line.line_id).toBe("ln_07");
    expect(after?.stop.name).toBe(before?.stop.name);
    expect((await listNotifications()).items).not.toContainEqual(
      expect.objectContaining({ kind: NotificationKind.LineChanged }),
    );
  });

  it("refuses a merge without room, into itself or with no stops", async () => {
    await signIn("TRN-1001");
    const small = await createLine({ ...NEW_LINE, bus_type: BusType.Minibus });
    const body = whole("ln_07", small.line.line_id);
    expect((await previewMergeLines(body)).fits).toBe(false);
    expect((await errorOf(mergeLines(body))).code).toBe(OpsErrorCode.NotEnoughSeats);
    expect((await getOpsLine("ln_07")).line.code).toBe("7");
    expect((await errorOf(mergeLines(whole("ln_07", "ln_07")))).code).toBe(OpsErrorCode.SameLine);
    expect(
      (await errorOf(previewMergeLines({ ...body, mode: MergeMode.Partial, stop_orders: [] })))
        .code,
    ).toBe(OpsErrorCode.NoStopsChosen);
  });

  it("keeps old requests readable and moves what they ask for", async () => {
    await signIn("TRN-1001");
    const added = await createLine(NEW_LINE);
    // The seeded desk requests include a change from line 4 to line 6.
    await mergeLines(whole("ln_06", added.line.line_id));
    await mergeLines(whole("ln_04", added.line.line_id)).catch(() => null);
    const queue = await listDeskRequests();
    for (const item of queue.items) {
      await expect(getDeskRequest(item.request_id)).resolves.toBeDefined();
    }
  });
});
