import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { login, requestOtp } from "@/features/auth/api";
import { resetAuthMock } from "@/features/auth/mock";
import { BusType } from "@/features/lines/schema";
import { isApiError, type ApiError } from "@/lib/api/errors";
import { tokenStore } from "@/lib/api/token-store";
import {
  createFleetRequest,
  getFleetRequest,
  getLineBuses,
  getPlanning,
  replyFleetRequest,
  updateLineSettings,
} from "./api";
import { mixSeats, suggestMix } from "./mix";
import { FleetRequestStatus, PlanningErrorCode } from "./schema";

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

beforeEach(() => resetAuthMock());
afterEach(() => tokenStore.set(null));

describe("bus mix", () => {
  it("covers the riders with the fewest empty seats", () => {
    expect(suggestMix(0)).toEqual([]);
    expect(mixSeats(suggestMix(50))).toBe(50);
    for (const riders of [7, 14, 57, 120, 200]) {
      const seats = mixSeats(suggestMix(riders));
      expect(seats).toBeGreaterThanOrEqual(riders);
      expect(seats - riders).toBeLessThan(14);
    }
  });
});

describe("bookings decide buses (mock server)", () => {
  it("never lowers a line's seats below its bookings", async () => {
    await signIn("TRN-1001");
    const line = await getLineBuses("ln_07");
    expect(line.booked).toBeGreaterThan(0);
    const error = await errorOf(updateLineSettings("ln_07", { total_seats: line.booked - 1 }));
    expect(error.code).toBe(PlanningErrorCode.SeatsBelowBooked);
    const planning = await getPlanning();
    expect(planning.lines.find((row) => row.line.line_id === "ln_07")?.booked).toBe(line.booked);
  });

  it("negotiates bus numbers with Abu El Hol turn by turn", async () => {
    await signIn("TRN-1001");
    const sent = await createFleetRequest({ items: [{ bus_type: BusType.LargeBus, count: 3 }] });
    expect(sent.status).toBe(FleetRequestStatus.WaitingCompany);
    expect(sent.your_turn).toBe(false);
    expect((await errorOf(replyFleetRequest(sent.request_id, { action: "accept" }))).code).toBe(
      PlanningErrorCode.NotYourTurn,
    );

    await signIn("BUS-1001");
    const countered = await replyFleetRequest(sent.request_id, {
      action: "counter",
      items: [{ bus_type: BusType.LargeBus, count: 2 }],
      note: "Two now",
    });
    expect(countered.status).toBe(FleetRequestStatus.WaitingOffice);

    await signIn("TRN-1001");
    const agreed = await replyFleetRequest(sent.request_id, { action: "accept" });
    expect(agreed.status).toBe(FleetRequestStatus.Agreed);
    const detail = await getFleetRequest(sent.request_id);
    expect(detail.units_needed).toEqual([{ bus_type: BusType.LargeBus, count: 2, offered: 0 }]);
    expect(detail.history.map((step) => step.action)).toEqual(["sent", "counter", "accept"]);
  });
});
