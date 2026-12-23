import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { login, requestOtp } from "@/features/auth/api";
import { resetAuthMock } from "@/features/auth/mock";
import { listNotifications } from "@/features/notifications/api";
import { resetNotificationsMock } from "@/features/notifications/mock";
import { NotificationKind } from "@/features/notifications/schema";
import { createComplaint, getRequest } from "@/features/requests/api";
import { resetRequestsMock } from "@/features/requests/mock-state";
import { ForwardTarget, RequestActor } from "@/features/requests/schema";
import { resetStudentMock } from "@/features/subscriptions/mock-state";
import { type ApiError, isApiError } from "@/lib/api/errors";
import { tokenStore } from "@/lib/api/token-store";
import {
  actOnDeskRequest,
  getDeskRequest,
  listForwardedComplaints,
  replyToForwardedComplaint,
} from "./api";
import { ForwardedErrorCode } from "./forwarded-schema";
import { DeskAction, DeskErrorCode, type DeskActionBody } from "./schema";

const SEIF = "240100102"; // active on line 7
const SEIF_GUARDIAN = "01000002001";
const NOV_2 = Date.parse("2026-11-02T08:00:00Z");
const WORDS = "The driver was speeding on the ring road.";

async function errorOf(promise: Promise<unknown>): Promise<ApiError> {
  const caught: unknown = await promise.then(
    () => null,
    (error: unknown) => error,
  );
  if (!isApiError(caught)) throw new Error("expected an ApiError");
  return caught;
}

async function signIn(identifier: string) {
  tokenStore.set(null);
  resetAuthMock();
  const challenge = await requestOtp(identifier);
  await login(identifier, challenge.demo_code ?? "");
}

function act(action: DeskAction, extra: Partial<DeskActionBody> = {}): DeskActionBody {
  return { action, note: null, refund_piasters: null, ...extra };
}

async function guardianComplaintNotes() {
  await signIn(SEIF_GUARDIAN);
  const { items } = await listNotifications({});
  return items.filter(
    (item) =>
      item.kind === NotificationKind.ComplaintForwarded ||
      item.kind === NotificationKind.ComplaintAction,
  );
}

describe("complaints: forwarded by the Transportation office, never a violation", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(NOV_2);
    resetAuthMock();
    resetStudentMock();
    resetRequestsMock();
    resetNotificationsMock();
  });
  afterEach(() => {
    vi.useRealTimers();
    tokenStore.set(null);
  });

  it("goes to Registration, HSE or the guardian, and the guardian never sees the student's words", async () => {
    await signIn(SEIF);
    const sent = await createComplaint({
      category: "driver_behaviour",
      line_id: "ln_07",
      happened_on: "2026-11-01",
      description: WORDS,
      attachments: [],
    });
    expect(await guardianComplaintNotes()).toEqual([]);

    await signIn("TRN-1001");
    // Not before it's opened.
    expect((await getDeskRequest(sent.request_id)).allowed_actions).not.toContain(
      DeskAction.Forward,
    );
    await actOnDeskRequest(sent.request_id, act(DeskAction.Open));
    expect((await getDeskRequest(sent.request_id)).allowed_actions).toContain(DeskAction.Forward);
    expect(
      (await errorOf(actOnDeskRequest(sent.request_id, act(DeskAction.Forward, { note: "Check" }))))
        .code,
    ).toBe(DeskErrorCode.ForwardTargetRequired);
    expect(
      (
        await errorOf(
          actOnDeskRequest(
            sent.request_id,
            act(DeskAction.Forward, { forward_to: ForwardTarget.Hse, note: "ok" }),
          ),
        )
      ).code,
    ).toBe(DeskErrorCode.NoteRequired);
    const toHse = await actOnDeskRequest(
      sent.request_id,
      act(DeskAction.Forward, {
        forward_to: ForwardTarget.Hse,
        note: "Please check the bus speed records.",
      }),
    );
    expect(toHse.forwards.map((forward) => forward.to)).toEqual([ForwardTarget.Hse]);
    expect(
      (
        await errorOf(
          actOnDeskRequest(
            sent.request_id,
            act(DeskAction.Forward, { forward_to: ForwardTarget.Hse, note: "Again please." }),
          ),
        )
      ).code,
    ).toBe(DeskErrorCode.AlreadyForwarded);
    // HSE is not the guardian: nothing for them yet.
    expect(await guardianComplaintNotes()).toEqual([]);

    await signIn("TRN-1001");
    await actOnDeskRequest(
      sent.request_id,
      act(DeskAction.Forward, {
        forward_to: ForwardTarget.Guardian,
        note: "We are looking into a driving complaint.",
      }),
    );
    const told = await guardianComplaintNotes();
    expect(told).toHaveLength(1);
    expect(told[0]?.kind).toBe(NotificationKind.ComplaintForwarded);
    expect(told[0]?.body).toBe("We are looking into a driving complaint.");
    expect(JSON.stringify(told)).not.toContain(WORDS);

    // The student sees both forwards in the history.
    await signIn(SEIF);
    const mine = await getRequest(sent.request_id);
    const office = mine.timeline.filter((event) => event.by === RequestActor.TransportOffice);
    // Opened, forwarded to HSE, the guardian told (in Arabic, the app's default).
    expect(office.map((event) => event.note)).toEqual([
      null,
      "أُحيلت شكواك إلى إدارة السلامة والصحة المهنية (HSE).",
      "أبلغ مكتب النقل ولي الأمر.",
    ]);

    // Closing with an action tells the guardian what was done.
    await signIn("TRN-1001");
    await actOnDeskRequest(
      sent.request_id,
      act(DeskAction.Resolve, { note: "The driver was warned in writing.", action_taken: true }),
    );
    const after = await guardianComplaintNotes();
    expect(after.map((item) => item.kind).sort()).toEqual([
      NotificationKind.ComplaintAction,
      NotificationKind.ComplaintForwarded,
    ]);
    expect(JSON.stringify(after)).not.toContain(WORDS);
  });

  it("finance can't forward, and a resolve without an action tells the guardian nothing", async () => {
    await signIn(SEIF);
    const payment = await createComplaint({
      category: "payment",
      line_id: null,
      happened_on: "2026-11-01",
      description: "I paid twice by mistake this month.",
      attachments: [],
    });
    await signIn("FIN-1001");
    await actOnDeskRequest(payment.request_id, act(DeskAction.Open));
    expect((await getDeskRequest(payment.request_id)).allowed_actions).not.toContain(
      DeskAction.Forward,
    );
    expect(
      (
        await errorOf(
          actOnDeskRequest(
            payment.request_id,
            act(DeskAction.Forward, { forward_to: ForwardTarget.Hse, note: "Please check." }),
          ),
        )
      ).code,
    ).toBe(DeskErrorCode.ActionNotAllowed);
    await actOnDeskRequest(
      payment.request_id,
      act(DeskAction.Resolve, { note: "The second payment was refunded." }),
    );
    expect(await guardianComplaintNotes()).toEqual([]);
  });

  it("HSE and Registration each see only their own forwards, reply once, and the office sees it", async () => {
    await signIn(SEIF);
    const sent = await createComplaint({
      category: "safety",
      line_id: "ln_07",
      happened_on: "2026-11-01",
      description: WORDS,
      attachments: [],
    });
    await signIn("TRN-1001");
    await actOnDeskRequest(sent.request_id, act(DeskAction.Open));
    for (const to of [ForwardTarget.Hse, ForwardTarget.Registration]) {
      await actOnDeskRequest(
        sent.request_id,
        act(DeskAction.Forward, { forward_to: to, note: `Please check this, ${to}.` }),
      );
    }

    await signIn("REG-1001");
    expect((await listForwardedComplaints()).items.map((item) => item.to)).toEqual([
      ForwardTarget.Registration,
    ]);
    await signIn("HSE-1001");
    const { items } = await listForwardedComplaints();
    expect(items.map((item) => item.to)).toEqual([ForwardTarget.Hse]);
    const forward = items[0];
    if (!forward) throw new Error("expected a forward");
    // HSE needs the whole complaint to act on it.
    expect(forward.request.kind === "complaint" && forward.request.details.description).toBe(WORDS);
    const replied = await replyToForwardedComplaint(forward.forward_id, {
      note: "The bus was inspected; brakes fixed.",
    });
    expect(replied.reply?.note).toBe("The bus was inspected; brakes fixed.");
    expect(
      (await errorOf(replyToForwardedComplaint(forward.forward_id, { note: "Again, done." }))).code,
    ).toBe(ForwardedErrorCode.AlreadyReplied);

    await signIn("ADM-1001");
    expect((await listForwardedComplaints()).items).toHaveLength(2);
    expect(
      (await errorOf(replyToForwardedComplaint(forward.forward_id, { note: "Admin reply." })))
        .status,
    ).toBe(403);

    await signIn("TRN-1001");
    const desk = await getDeskRequest(sent.request_id);
    expect(desk.forwards.find((item) => item.to === ForwardTarget.Hse)?.reply?.note).toBe(
      "The bus was inspected; brakes fixed.",
    );
    // HSE isn't a request office for complaints: the desk itself stays closed to it.
    await signIn("HSE-1001");
    expect((await errorOf(getDeskRequest(sent.request_id))).status).toBe(404);
  });
});
