import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { listAudit } from "@/features/admin-system/api";
import { resetAudit } from "@/features/admin-system/mock-log";
import { login, requestOtp } from "@/features/auth/api";
import { resetAuthMock } from "@/features/auth/mock";
import { resetCrewMock } from "@/features/crew/mock-state";
import { listLines } from "@/features/lines/api";
import { resetMockLines } from "@/features/lines/mock-lines-state";
import { BusType } from "@/features/lines/schema";
import { listNotifications } from "@/features/notifications/api";
import { NotificationKind } from "@/features/notifications/schema";
import { getMySubscription } from "@/features/subscriptions/api";
import { resetStudentMock } from "@/features/subscriptions/mock-state";
import { ServerErrorCode, isApiError, type ApiError } from "@/lib/api/errors";
import { tokenStore } from "@/lib/api/token-store";
import { createLine, deleteLine, getOpsLine, listOpsLines, mergeLines, previewMerge } from "./api";
import { LineAdminErrorCode, MergeMode, type CreateLineBody } from "./schema";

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

function newLine(code: string, busType: BusType = BusType.LargeBus): CreateLineBody {
  return {
    code,
    name_ar: "خط تجربة",
    name_en: "Test line",
    bus_type: busType,
    plate: "ت ج ر 1234",
    driver: { name_ar: "سواق تجربة", name_en: "Test Driver", phone: "01000009001" },
    stops: [
      { pickup_time: "07:40", name_ar: "محطة أ", name_en: "Stop A" },
      { pickup_time: "07:55", name_ar: "محطة ب", name_en: "Stop B" },
    ],
  };
}

beforeEach(() => {
  resetAuthMock();
  resetCrewMock();
  resetMockLines();
  resetStudentMock();
  resetAudit();
});
afterEach(() => tokenStore.set(null));

describe("Transportation office adds, deletes and merges lines (mock server)", () => {
  it("adds a line students can book, refusing a taken number or stops out of order", async () => {
    await signIn("TRN-1001");
    const created = await createLine(newLine("99", BusType.Coaster));
    expect(created.bus.seats).toBe(21);
    expect(created.subscribers).toBe(0);
    expect((await errorOf(createLine(newLine("7")))).code).toBe(LineAdminErrorCode.LineCodeTaken);
    const backwards = newLine("98");
    backwards.stops.reverse();
    expect((await errorOf(createLine(backwards))).code).toBe(LineAdminErrorCode.StopsNotInOrder);

    await signIn("240100101");
    expect((await listLines()).some((line) => line.code === "99")).toBe(true);
  });

  it("is the Transportation office's alone: the super admin only watches", async () => {
    await signIn("ADM-1001");
    expect((await errorOf(createLine(newLine("99")))).code).toBe(ServerErrorCode.Forbidden);
    expect((await errorOf(deleteLine("ln_07"))).code).toBe(ServerErrorCode.Forbidden);
  });

  it("deletes an empty line, never one with subscribers", async () => {
    await signIn("TRN-1001");
    expect((await errorOf(deleteLine("ln_07"))).code).toBe(LineAdminErrorCode.LineHasSubscribers);
    const created = await createLine(newLine("99"));
    await deleteLine(created.line.line_id);
    expect((await listOpsLines()).items.some((item) => item.line.code === "99")).toBe(false);
  });

  it("refuses a merge the bus can't seat", async () => {
    await signIn("TRN-1001");
    const body = { from_line_id: "ln_05", into_line_id: "ln_06", mode: MergeMode.Full };
    expect((await previewMerge(body)).fits).toBe(false);
    expect((await errorOf(mergeLines(body))).code).toBe(LineAdminErrorCode.NotEnoughSeats);
    expect((await errorOf(mergeLines({ ...body, into_line_id: "ln_05" }))).code).toBe(
      LineAdminErrorCode.SameLine,
    );
  });

  it("merges a whole small line into a big one and deletes it", async () => {
    await signIn("TRN-1001");
    const big = await createLine(newLine("90"));
    const result = await mergeLines({
      from_line_id: "ln_01_1",
      into_line_id: big.line.line_id,
      mode: MergeMode.Full,
    });
    expect(result.from_line_deleted).toBe(true);
    expect(result.moved_students).toBe(14);
    const after = await getOpsLine(big.line.line_id);
    expect(after.subscribers).toBe(14);
    expect(after.stops).toBe(2 + 6);
    expect((await listOpsLines()).items.some((item) => item.line.line_id === "ln_01_1")).toBe(
      false,
    );

    await signIn("ADM-1001");
    const log = await listAudit();
    expect(log.items.filter((entry) => entry.action === "lines_merged")).toHaveLength(1);
    expect(log.items.some((entry) => entry.action === "line_created")).toBe(true);
  });

  it("moves part of a line: the students on those stops and their guardians are told", async () => {
    await signIn("TRN-1001");
    const big = await createLine(newLine("90"));
    const before = await getOpsLine("ln_07");
    // Seif (240100102) waits at line 7's second stop, El Shams Square, 07:50.
    const result = await mergeLines({
      from_line_id: "ln_07",
      into_line_id: big.line.line_id,
      mode: MergeMode.Partial,
      stop_orders: [2],
    });
    expect(result.from_line_deleted).toBe(false);
    const line7 = await getOpsLine("ln_07");
    expect(line7.stops).toBe(before.stops - 1);
    expect(line7.subscribers).toBe(before.subscribers - result.moved_students);

    await signIn("240100102");
    const mine = await getMySubscription();
    expect(mine.subscription?.line.line_id).toBe(big.line.line_id);
    expect(mine.subscription?.stop.pickup_time).toBe("07:50");
    expect(mine.subscription?.stop.stop_id).toBe(`${big.line.line_id}_s2`);
    const notices = await listNotifications();
    expect(notices.items.some((item) => item.kind === NotificationKind.LineChanged)).toBe(true);

    await signIn("01000002001");
    const guardian = await listNotifications();
    expect(guardian.items.some((item) => item.kind === NotificationKind.LineChanged)).toBe(true);
  });
});
