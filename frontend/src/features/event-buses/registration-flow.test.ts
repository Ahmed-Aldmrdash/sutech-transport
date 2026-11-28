import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { login, requestOtp } from "@/features/auth/api";
import { resetAuthMock } from "@/features/auth/mock";
import { listNotifications } from "@/features/notifications/api";
import { NotificationKind } from "@/features/notifications/schema";
import { ServerErrorCode, isApiError, type ApiError } from "@/lib/api/errors";
import { tokenStore } from "@/lib/api/token-store";
import { cancelEvent } from "./api";
import { resetEventsMock } from "./mock-state";
import {
  cancelEventRegistration,
  closeEventRegistration,
  getEventRegistration,
  listStudentEvents,
  openEventRegistration,
  registerForEvent,
} from "./registration-api";
import { RegistrationErrorCode, RegistrationStatus } from "./registration-schema";
import { resetRegistrationsMock } from "./registration-state";

/** Waiting for Abu El Hol, in 3 days: not open yet. */
const WAITING = "evt_seed_1";
/** Open Day, confirmed, in 9 days: registration open with 3 students in. */
const OPEN_DAY = "evt_seed_2";
/** Declined by the company. */
const DECLINED = "evt_seed_4";
const HOUR = 60 * 60 * 1000;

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

const inHours = (hours: number) => new Date(Date.now() + hours * HOUR).toISOString();

beforeEach(() => {
  resetAuthMock();
  resetEventsMock();
  resetRegistrationsMock();
});
afterEach(() => tokenStore.set(null));

describe("event registration (mock server)", () => {
  it("lets the office open it once, within the seats and before the bus leaves", async () => {
    await signIn("TRN-1001");
    const before = await getEventRegistration(WAITING);
    expect(before.registration).toBeNull();
    expect(before.can_open).toBe(true);
    expect(before.places_max).toBe(150);

    const tooMany = await errorOf(
      openEventRegistration(WAITING, { closes_at: inHours(24), places: 151 }),
    );
    expect(tooMany.code).toBe(RegistrationErrorCode.PlacesInvalid);
    const late = await errorOf(
      openEventRegistration(WAITING, { closes_at: inHours(24 * 30), places: 40 }),
    );
    expect(late.code).toBe(RegistrationErrorCode.ClosesAtInvalid);
    const past = await errorOf(
      openEventRegistration(WAITING, { closes_at: inHours(-1), places: 40 }),
    );
    expect(past.code).toBe(RegistrationErrorCode.ClosesAtInvalid);

    const opened = await openEventRegistration(WAITING, { closes_at: inHours(24), places: 2 });
    expect(opened.registration?.status).toBe(RegistrationStatus.Open);
    const again = await errorOf(
      openEventRegistration(WAITING, { closes_at: inHours(24), places: 2 }),
    );
    expect(again.code).toBe(RegistrationErrorCode.AlreadyOpen);

    const declined = await errorOf(
      openEventRegistration(DECLINED, { closes_at: inHours(24), places: 2 }),
    );
    expect(declined.code).toBe(RegistrationErrorCode.EventNotOpenable);
  });

  it("lets a student register once, until the places are taken, and give the place back", async () => {
    await signIn("TRN-1001");
    await openEventRegistration(WAITING, { closes_at: inHours(24), places: 1 });

    await signIn("240100101");
    const list = await listStudentEvents();
    expect(list.items.map((item) => item.event_id)).toEqual([WAITING, OPEN_DAY]);
    const mine = await registerForEvent(WAITING, { phone: "01000001001", note: "Front seat" });
    expect(mine.my_registration?.phone).toBe("01000001001");
    expect(mine.registration.status).toBe(RegistrationStatus.Full);
    const twice = await errorOf(registerForEvent(WAITING, { phone: "01000001001", note: null }));
    expect(twice.code).toBe(RegistrationErrorCode.AlreadyRegistered);

    await signIn("240100102");
    const full = await errorOf(registerForEvent(WAITING, { phone: "01000001002", note: null }));
    expect(full.code).toBe(RegistrationErrorCode.EventFull);
    // A full event the student isn't in stays on the list, marked full.
    expect((await listStudentEvents()).items[0]?.registration.status).toBe(RegistrationStatus.Full);

    await signIn("TRN-1001");
    const office = await getEventRegistration(WAITING);
    expect(office.items).toHaveLength(1);
    expect(office.items[0]).toMatchObject({ identifier: "240100101", note: "Front seat" });

    await signIn("240100101");
    const back = await cancelEventRegistration(WAITING);
    expect(back.my_registration).toBeNull();
    expect(back.registration.status).toBe(RegistrationStatus.Open);
  });

  it("closes early when the office closes it, and only the office may", async () => {
    await signIn("ADM-1001");
    const viewed = await getEventRegistration(OPEN_DAY);
    expect(viewed.can_manage).toBe(false);
    expect(viewed.items).toHaveLength(3);
    expect((await errorOf(closeEventRegistration(OPEN_DAY))).code).toBe(ServerErrorCode.Forbidden);

    await signIn("TRN-1001");
    const closed = await closeEventRegistration(OPEN_DAY);
    expect(closed.registration?.status).toBe(RegistrationStatus.Closed);

    await signIn("240100101");
    expect(await listStudentEvents()).toEqual({ items: [] });
    const late = await errorOf(registerForEvent(OPEN_DAY, { phone: "01000001001", note: null }));
    expect(late.code).toBe(RegistrationErrorCode.RegistrationClosed);
  });

  it("is for students only", async () => {
    await signIn("EMP-2001");
    expect((await errorOf(listStudentEvents())).code).toBe(ServerErrorCode.Forbidden);
    await signIn("FIN-1001");
    expect((await errorOf(getEventRegistration(OPEN_DAY))).code).toBe(ServerErrorCode.Forbidden);
  });

  it("tells every student it opened, and the registered ones when it is cancelled", async () => {
    await signIn("TRN-1001");
    await openEventRegistration(WAITING, { closes_at: inHours(24), places: 10 });
    await signIn("240100101");
    await registerForEvent(WAITING, { phone: "01000001001", note: null });
    await signIn("TRN-1001");
    await cancelEvent(WAITING, { reason: "The training centre moved the date." });

    await signIn("240100101");
    const told = (await listNotifications()).items.filter(
      (item) => item.kind === NotificationKind.EventRegistration,
    );
    expect(told.map((item) => item.notification_id)).toEqual(
      expect.arrayContaining([
        `ntf_evt_open_${WAITING}`,
        `ntf_evt_cancel_${WAITING}_usr_student_1`,
      ]),
    );
    await signIn("240100102");
    const other = (await listNotifications()).items.filter(
      (item) => item.kind === NotificationKind.EventRegistration,
    );
    expect(other.some((item) => item.notification_id.startsWith("ntf_evt_cancel_"))).toBe(false);
  });
});
