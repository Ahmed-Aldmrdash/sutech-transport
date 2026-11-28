import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { login, requestOtp } from "@/features/auth/api";
import { resetAuthMock } from "@/features/auth/mock";
import {
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
} from "@/features/notifications/api";
import { resetNotificationsMock } from "@/features/notifications/mock";
import { NotificationKind, NotificationTarget } from "@/features/notifications/schema";
import { actOnDeskRequest, getDeskRequest, listDeskRequests } from "@/features/request-desk/api";
import { DeskErrorCode, type DeskAction } from "@/features/request-desk/schema";
import { getMySubscription } from "@/features/subscriptions/api";
import { resetStudentMock } from "@/features/subscriptions/mock-state";
import { SubscriptionStatus } from "@/features/subscriptions/schema";
import { type ApiError, isApiError } from "@/lib/api/errors";
import { tokenStore } from "@/lib/api/token-store";
import {
  createComplaint,
  createLineChange,
  createModelPermit,
  createRefund,
  getRefundPolicy,
  getRequest,
  approveAsGuardian,
  listGuardianApprovals,
  listMyRequests,
  refuseAsGuardian,
  withdrawRequest,
} from "./api";
import { bookingOnDate } from "./mock-riding-line";
import { resetRequestsMock } from "./mock-state";
import {
  RequestErrorCode,
  RequestKind,
  RequestStatus,
  RequestActor,
  type CreateLineChangeBody,
  type CreateModelPermitBody,
  type CreateRefundBody,
} from "./schema";

const MARIAM = "240100102"; // Seif, active on line 7 since September
const AHMED = "240100101"; // no booking
const YOUSSEF = "260100111"; // active on line 12; his guardian has an account
const GUARDIAN = "01000002000"; // Ziad's and Yassin's father
const SEIF_GUARDIAN = "01000002001"; // Seif's father
const NOV_2 = Date.parse("2026-11-02T08:00:00Z");
const OCT_1 = Date.parse("2026-10-01T08:00:00Z");
/** Seif's father approves at once, so the office gets the request then. */
const OFFICE_GETS_IT = NOV_2;

const DOCUMENT = {
  file_name: "report.pdf",
  content_type: "application/pdf" as const,
  data_base64: "AAAA",
};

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

/** Seif's father approves the request in the app, then Seif is back on his phone. */
async function seifsFatherApproves(requestId: string) {
  tokenStore.set(null);
  resetAuthMock();
  await signIn(SEIF_GUARDIAN);
  await approveAsGuardian(requestId, { note: null });
  tokenStore.set(null);
  resetAuthMock();
  await signIn(MARIAM);
}

/**
 * An office member (Transportation, or finance for refunds) acts on the request, then the
 * student signs back in. Nothing moves by itself: the office decides.
 */
async function officeActs(
  student: string,
  requestId: string,
  action: DeskAction,
  options: { note?: string | null; refund?: number | null; office?: string } = {},
) {
  tokenStore.set(null);
  resetAuthMock();
  await signIn(options.office ?? "TRN-1001");
  const result = await actOnDeskRequest(requestId, {
    action,
    note: options.note ?? null,
    refund_piasters: options.refund ?? null,
  });
  tokenStore.set(null);
  resetAuthMock();
  await signIn(student);
  return result;
}

function at(time: number) {
  vi.setSystemTime(time);
}

function lineChange(overrides: Partial<CreateLineChangeBody> = {}): CreateLineChangeBody {
  return {
    to_line_id: "ln_12",
    to_stop_id: "ln_12_s3",
    duration: "permanent",
    starts_on: "2026-11-02",
    ends_on: null,
    reason: "We moved to a new flat near this line.",
    student_phone: "01000006684",
    guardian_name: "Hossam Lotfy",
    guardian_phone: "01000007684",
    ...overrides,
  };
}

function modelPermit(overrides: Partial<CreateModelPermitBody> = {}): CreateModelPermitBody {
  return {
    material: "Wood and acrylic",
    dimensions: "60 × 40 × 30 cm",
    purpose: "display",
    purpose_other: null,
    destination: "Project exhibition, building B",
    entry_date: "2026-11-05",
    entry_time: "07:30",
    exit_date: "2026-11-05",
    exit_time: "16:00",
    supervisor_name: "Dr. Nihal",
    declaration_accepted: true,
    ...overrides,
  };
}

function refund(
  subscriptionId: string,
  overrides: Partial<CreateRefundBody> = {},
): CreateRefundBody {
  return {
    subscription_id: subscriptionId,
    reason: "standard",
    explanation: "I will come to campus by car from now on.",
    guardian_name: "Hossam Lotfy",
    guardian_phone: "01000007684",
    guardian_consent: true,
    documents: [],
    ...overrides,
  };
}

describe("student requests (mock server)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    at(NOV_2);
    resetAuthMock();
    resetStudentMock();
    resetRequestsMock();
    resetNotificationsMock();
  });
  afterEach(() => {
    vi.useRealTimers();
    tokenStore.set(null);
  });

  it("a line change moves through review to approval and moves the booking", async () => {
    await signIn(MARIAM);
    const sent = await createLineChange(lineChange());
    expect(sent.status).toBe(RequestStatus.AwaitingGuardian);
    expect(sent.reference).toMatch(/^REQ-2026-\d{4}$/);
    expect((await errorOf(createLineChange(lineChange()))).code).toBe(
      RequestErrorCode.RequestAlreadyOpen,
    );
    await seifsFatherApproves(sent.request_id);

    at(OFFICE_GETS_IT + 60_000);
    // Waits for the office however long it takes.
    expect((await getRequest(sent.request_id)).status).toBe(RequestStatus.Submitted);

    await officeActs(MARIAM, sent.request_id, "open", { note: "Checking seats on line 12." });
    const reviewing = await getRequest(sent.request_id);
    expect(reviewing.status).toBe(RequestStatus.InReview);
    expect(reviewing.timeline.at(-1)?.note).toBe("Checking seats on line 12.");

    await officeActs(MARIAM, sent.request_id, "approve");
    const decided = await getRequest(sent.request_id);
    expect(decided.status).toBe(RequestStatus.Approved);
    expect(decided.timeline.map((event) => [event.status, event.by])).toEqual([
      [RequestStatus.AwaitingGuardian, RequestActor.Student],
      [RequestStatus.Submitted, RequestActor.Guardian],
      [RequestStatus.InReview, RequestActor.TransportOffice],
      [RequestStatus.Approved, RequestActor.TransportOffice],
    ]);
    const { subscription } = await getMySubscription();
    expect(subscription?.line.line_id).toBe("ln_12");
    expect(subscription?.stop.stop_id).toBe("ln_12_s3");
  });

  it("a line change waits for the guardian, who approves or refuses it in the app", async () => {
    await signIn(YOUSSEF);
    const first = await createLineChange(
      lineChange({ to_line_id: "ln_05", to_stop_id: "ln_05_s1" }),
    );
    // No guardian answer: it never reaches the office on its own.
    at(NOV_2 + 3_600_000);
    expect((await getRequest(first.request_id)).status).toBe(RequestStatus.AwaitingGuardian);

    tokenStore.set(null);
    await signIn(GUARDIAN);
    const { approvals } = await listGuardianApprovals();
    expect(approvals).toHaveLength(1);
    expect(approvals[0]?.student_id).toBe("usr_student_11");
    const refused = await refuseAsGuardian(first.request_id, { note: "Too far from home." });
    expect(refused.status).toBe(RequestStatus.Rejected);
    expect(refused.timeline.at(-1)).toMatchObject({
      by: RequestActor.Guardian,
      note: "Too far from home.",
    });
    // For 10 minutes the guardian may still change their mind; after that the answer stands.
    const { approvals: answered } = await listGuardianApprovals();
    expect(answered[0]?.can_change_until).not.toBeNull();
    at(Date.now() + 11 * 60 * 1000);
    expect((await listGuardianApprovals()).approvals[0]?.can_change_until).toBeNull();
    expect((await errorOf(approveAsGuardian(first.request_id, { note: null }))).code).toBe(
      RequestErrorCode.NotAwaitingGuardian,
    );

    tokenStore.set(null);
    await signIn(YOUSSEF);
    const second = await createLineChange(
      lineChange({ to_line_id: "ln_05", to_stop_id: "ln_05_s1" }),
    );
    tokenStore.set(null);
    await signIn(GUARDIAN);
    const approved = await approveAsGuardian(second.request_id, { note: null });
    expect(approved.status).toBe(RequestStatus.Submitted);
    expect(approved.timeline.at(-1)?.by).toBe(RequestActor.Guardian);

    // Another student's request is not the guardian's to answer.
    tokenStore.set(null);
    await signIn(MARIAM);
    const omars = await createLineChange(lineChange());
    tokenStore.set(null);
    await signIn(GUARDIAN);
    expect((await errorOf(approveAsGuardian(omars.request_id, { note: null }))).code).toBe(
      "NOT_YOUR_CHILD",
    );
  });

  it("a guardian who refused by mistake can approve within 10 minutes", async () => {
    await signIn(YOUSSEF);
    const sent = await createLineChange(
      lineChange({ to_line_id: "ln_05", to_stop_id: "ln_05_s1" }),
    );
    tokenStore.set(null);
    await signIn(GUARDIAN);
    await refuseAsGuardian(sent.request_id, { note: null });
    at(NOV_2 + 5 * 60 * 1000);
    const changed = await approveAsGuardian(sent.request_id, { note: null });
    expect(changed.status).toBe(RequestStatus.Submitted);
    // Approving again is not a change: nothing to do.
    expect((await errorOf(approveAsGuardian(sent.request_id, { note: null }))).code).toBe(
      RequestErrorCode.NotAwaitingGuardian,
    );
  });

  it("an approved temporary change moves the student only for its dates", async () => {
    await signIn(YOUSSEF);
    const sent = await createLineChange(
      lineChange({
        to_line_id: "ln_06",
        to_stop_id: "ln_06_s2",
        duration: "temporary",
        starts_on: "2026-11-03",
        ends_on: "2026-11-05",
      }),
    );
    tokenStore.set(null);
    await signIn(GUARDIAN);
    await approveAsGuardian(sent.request_id, { note: null });
    await officeActs(GUARDIAN, sent.request_id, "approve");
    expect(bookingOnDate("usr_student_11", "2026-11-02")?.lineId).toBe("ln_12");
    expect(bookingOnDate("usr_student_11", "2026-11-03")?.lineId).toBe("ln_06");
    expect(bookingOnDate("usr_student_11", "2026-11-05")?.lineId).toBe("ln_06");
    expect(bookingOnDate("usr_student_11", "2026-11-06")?.lineId).toBe("ln_12");
    // The base subscription stays on line 12.
    tokenStore.set(null);
    await signIn(YOUSSEF);
    expect((await getMySubscription()).subscription?.line.line_id).toBe("ln_12");
  });

  it("request numbers are unique across students", async () => {
    await signIn(YOUSSEF);
    const first = await createLineChange(
      lineChange({ to_line_id: "ln_05", to_stop_id: "ln_05_s1" }),
    );
    tokenStore.set(null);
    await signIn(MARIAM);
    const second = await createLineChange(lineChange());
    expect(second.reference).not.toBe(first.reference);
  });

  it("a change to a full line can't be approved, only refused with a reason", async () => {
    await signIn(MARIAM);
    const sent = await createLineChange(
      lineChange({ to_line_id: "ln_02", to_stop_id: "ln_02_s1" }),
    );
    await seifsFatherApproves(sent.request_id);
    tokenStore.set(null);
    await signIn("TRN-1001");
    expect(
      (
        await errorOf(
          actOnDeskRequest(sent.request_id, {
            action: "approve",
            note: null,
            refund_piasters: null,
          }),
        )
      ).code,
    ).toBe(DeskErrorCode.SeatUnavailable);
    expect(
      (
        await errorOf(
          actOnDeskRequest(sent.request_id, { action: "reject", note: " ", refund_piasters: null }),
        )
      ).code,
    ).toBe(DeskErrorCode.NoteRequired);
    // Refunds and payment complaints are finance's, not the Transportation office's.
    await officeActs(MARIAM, sent.request_id, "reject", { note: "Line 2 is full." });
    const decided = await getRequest(sent.request_id);
    expect(decided.status).toBe(RequestStatus.Rejected);
    expect((await getMySubscription()).subscription?.line.line_id).toBe("ln_07");
  });

  it("checks the line change like the university form", async () => {
    await signIn(MARIAM);
    expect(
      (await errorOf(createLineChange(lineChange({ to_line_id: "ln_07", to_stop_id: "ln_07_s1" }))))
        .code,
    ).toBe(RequestErrorCode.SameLine);
    expect((await errorOf(createLineChange(lineChange({ starts_on: "2026-10-01" })))).code).toBe(
      RequestErrorCode.InvalidDates,
    );
    const temporaryWithoutEnd = await errorOf(
      createLineChange(lineChange({ duration: "temporary", ends_on: null })),
    );
    expect(temporaryWithoutEnd.code).toBe("invalid_request");

    tokenStore.set(null);
    await signIn(AHMED);
    expect((await errorOf(createLineChange(lineChange()))).code).toBe(
      RequestErrorCode.NoActiveSubscription,
    );
  });

  it("after November 1 only exceptional refunds, with documents, are accepted", async () => {
    await signIn(MARIAM);
    const policy = await getRefundPolicy();
    expect(policy.today_deduction_percent).toBe(100);
    expect(policy.paid_piasters).toBe(1_500_000);
    expect(policy.windows).toHaveLength(3);
    const subscriptionId = policy.subscription_id ?? "";

    expect((await errorOf(createRefund(refund(subscriptionId)))).code).toBe(
      RequestErrorCode.RefundWindowClosed,
    );
    expect((await errorOf(createRefund(refund(subscriptionId, { reason: "medical" })))).code).toBe(
      RequestErrorCode.DocumentsRequired,
    );
    const sent = await createRefund(
      refund(subscriptionId, { reason: "medical", documents: [DOCUMENT] }),
    );
    expect(sent.kind).toBe(RequestKind.Refund);
    if (sent.kind !== RequestKind.Refund) return;
    expect(sent.details.estimated_refund_piasters).toBeNull();
    expect(sent.details.attachments[0]?.file_name).toBe("report.pdf");
    // Seif's father has an account: the refund waits for him before Finance sees it.
    expect(sent.status).toBe(RequestStatus.AwaitingGuardian);
    await seifsFatherApproves(sent.request_id);

    // The university decides exceptional cases; finance records the amount it set.
    tokenStore.set(null);
    await signIn("TRN-1001");
    expect((await errorOf(getDeskRequest(sent.request_id))).status).toBe(404);
    tokenStore.set(null);
    await signIn("FIN-1001");
    expect(
      (
        await errorOf(
          actOnDeskRequest(sent.request_id, {
            action: "approve",
            note: null,
            refund_piasters: null,
          }),
        )
      ).code,
    ).toBe(DeskErrorCode.RefundAmountInvalid);
    await officeActs(MARIAM, sent.request_id, "open", { office: "FIN-1001" });
    expect((await getRequest(sent.request_id)).status).toBe(RequestStatus.InReview);
    expect((await getMySubscription()).subscription?.status).toBe(SubscriptionStatus.Active);
    await officeActs(MARIAM, sent.request_id, "approve", { office: "FIN-1001", refund: 750_000 });
    const decided = await getRequest(sent.request_id);
    if (decided.kind !== RequestKind.Refund) throw new Error("expected a refund");
    expect(decided.details.approved_refund_piasters).toBe(750_000);
    expect(decided.timeline.at(-1)?.by).toBe(RequestActor.Finance);
    expect((await getMySubscription()).subscription?.status).toBe(SubscriptionStatus.Cancelled);
  });

  it("in the 25% window an ordinary refund is approved and ends the subscription", async () => {
    at(OCT_1);
    await signIn(MARIAM);
    const policy = await getRefundPolicy();
    expect(policy.today_deduction_percent).toBe(25);
    const sent = await createRefund(refund(policy.subscription_id ?? ""));
    if (sent.kind !== RequestKind.Refund) throw new Error("expected a refund");
    expect(sent.details.estimated_refund_piasters).toBe(1_125_000);
    await seifsFatherApproves(sent.request_id);

    await officeActs(MARIAM, sent.request_id, "approve", { office: "FIN-1001" });
    const approved = await getRequest(sent.request_id);
    expect(approved.status).toBe(RequestStatus.Approved);
    if (approved.kind !== RequestKind.Refund) throw new Error("expected a refund");
    expect(approved.details.approved_refund_piasters).toBe(1_125_000);
    expect((await getMySubscription()).subscription?.status).toBe(SubscriptionStatus.Cancelled);
  });

  it("a refund waits for the guardian: approved it reaches Finance, refused it never does", async () => {
    at(OCT_1);
    await signIn(MARIAM);
    const subscriptionId = (await getRefundPolicy()).subscription_id ?? "";
    const first = await createRefund(refund(subscriptionId));
    expect(first.status).toBe(RequestStatus.AwaitingGuardian);

    // Finance can't see it, open it or act on it while the guardian hasn't answered.
    tokenStore.set(null);
    await signIn("FIN-1001");
    expect((await listDeskRequests({})).items.map((item) => item.request_id)).not.toContain(
      first.request_id,
    );
    expect((await errorOf(getDeskRequest(first.request_id))).status).toBe(404);
    expect(
      (
        await errorOf(
          actOnDeskRequest(first.request_id, { action: "open", note: null, refund_piasters: null }),
        )
      ).status,
    ).toBe(404);

    // The guardian sees the refund on the approvals page and refuses: closed for good.
    tokenStore.set(null);
    await signIn(SEIF_GUARDIAN);
    const { approvals } = await listGuardianApprovals();
    expect(approvals.map((item) => item.request.kind)).toEqual([RequestKind.Refund]);
    await refuseAsGuardian(first.request_id, { note: "We'll talk at home." });
    at(OCT_1 + 11 * 60 * 1000);
    tokenStore.set(null);
    await signIn("FIN-1001");
    expect((await errorOf(getDeskRequest(first.request_id))).status).toBe(404);
    tokenStore.set(null);
    await signIn("ADM-1001");
    expect((await errorOf(getDeskRequest(first.request_id))).status).toBe(404);

    // A new refund the guardian approves reaches Finance.
    tokenStore.set(null);
    await signIn(MARIAM);
    expect((await getRequest(first.request_id)).status).toBe(RequestStatus.Rejected);
    const second = await createRefund(refund(subscriptionId));
    await seifsFatherApproves(second.request_id);
    expect((await getRequest(second.request_id)).status).toBe(RequestStatus.Submitted);
    tokenStore.set(null);
    await signIn("FIN-1001");
    const desk = await getDeskRequest(second.request_id);
    expect(desk.request.timeline.some((event) => event.by === RequestActor.Guardian)).toBe(true);
  });

  it("the guardian gets a reminder after 24 hours without an answer", async () => {
    await signIn(YOUSSEF);
    await createLineChange(lineChange({ to_line_id: "ln_05", to_stop_id: "ln_05_s1" }));
    tokenStore.set(null);
    await signIn(GUARDIAN);
    const reminders = async () =>
      (await listNotifications({})).items.filter((item) =>
        item.notification_id.startsWith("ntf_approve_reminder_"),
      );
    expect(await reminders()).toHaveLength(0);
    at(NOV_2 + 25 * 60 * 60 * 1000);
    expect(await reminders()).toHaveLength(1);
  });

  it("a complaint is answered, and a new one can be withdrawn until the office opens it", async () => {
    await signIn(AHMED);
    const early = {
      category: "delay" as const,
      line_id: null,
      happened_on: "2026-11-01",
      description: "Asking before booking.",
    };
    expect((await errorOf(createComplaint({ ...early, attachments: [] }))).code).toBe(
      RequestErrorCode.NoActiveSubscription,
    );
    expect(
      (await errorOf(createComplaint({ ...early, category: "payment", attachments: [] }))).code,
    ).toBe(RequestErrorCode.NoSubscription);
    tokenStore.set(null);
    await signIn(MARIAM);
    const complaint = {
      category: "driver_behaviour" as const,
      line_id: "ln_07",
      happened_on: "2026-11-01",
      description: "The driver was speeding on the ring road.",
      attachments: [],
    };
    expect((await errorOf(createComplaint({ ...complaint, happened_on: "2026-11-03" }))).code).toBe(
      RequestErrorCode.InvalidDates,
    );
    const first = await createComplaint(complaint);
    const second = await createComplaint(complaint);
    expect((await withdrawRequest(second.request_id)).status).toBe(RequestStatus.Withdrawn);

    await officeActs(MARIAM, first.request_id, "resolve", { note: "The driver was warned." });
    const answered = await getRequest(first.request_id);
    expect(answered.status).toBe(RequestStatus.Resolved);
    expect(answered.timeline.at(-1)?.note).toBe("The driver was warned.");
    expect(
      (
        await errorOf(
          actOnDeskRequest(second.request_id, {
            action: "open",
            note: null,
            refund_piasters: null,
          }),
        )
      ).status,
    ).toBe(403);
    expect((await errorOf(withdrawRequest(first.request_id))).code).toBe(
      RequestErrorCode.NotWithdrawable,
    );
    const complaints = await listMyRequests(RequestKind.Complaint);
    expect(complaints.slice(0, 2).map((item) => item.request_id)).toEqual([
      second.request_id,
      first.request_id,
    ]);
  });
});

describe("model permit (mock server)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    at(NOV_2);
    resetAuthMock();
    resetStudentMock();
    resetRequestsMock();
    resetNotificationsMock();
  });
  afterEach(() => {
    vi.useRealTimers();
    tokenStore.set(null);
  });

  it("fills the student, bus and driver, and HSE (not Transportation) answers it", async () => {
    await signIn(MARIAM);
    const sent = await createModelPermit(modelPermit());
    expect(sent.kind).toBe(RequestKind.ModelPermit);
    if (sent.kind !== RequestKind.ModelPermit) return;
    expect(sent.details.university_id).toBe(MARIAM);
    expect(sent.details.student_name).toBe("سيف حسام لطفي");
    expect(sent.details.line.line_id).toBe("ln_07");
    expect(sent.details.driver_name).toBeTruthy();
    expect(sent.details.driver_phone).toMatch(/^01\d{9}$/);
    expect((await errorOf(createModelPermit(modelPermit()))).code).toBe(
      RequestErrorCode.RequestAlreadyOpen,
    );

    tokenStore.set(null);
    await signIn("TRN-1001");
    expect((await errorOf(getDeskRequest(sent.request_id))).status).toBe(404);
    tokenStore.set(null);
    await signIn("HSE-1001");
    const desk = await getDeskRequest(sent.request_id);
    expect(desk.allowed_actions).toEqual(["open", "approve", "reject"]);
    expect(desk.suggested_replies.open).toContain("Dr. Nihal");
    await officeActs(MARIAM, sent.request_id, "open", {
      note: desk.suggested_replies.open,
      office: "HSE-1001",
    });
    expect((await getRequest(sent.request_id)).timeline.at(-1)?.note).toContain("Dr. Nihal");

    await officeActs(MARIAM, sent.request_id, "approve", {
      note: "HSE signed.",
      office: "HSE-1001",
    });
    const decided = await getRequest(sent.request_id);
    expect(decided.status).toBe(RequestStatus.Approved);
    expect(decided.timeline.at(-1)?.by).toBe(RequestActor.Safety);
    expect((await listMyRequests(RequestKind.ModelPermit)).map((item) => item.request_id)).toEqual([
      sent.request_id,
    ]);
  });

  it("checks the permit like the university form", async () => {
    await signIn(MARIAM);
    expect(
      (
        await errorOf(
          createModelPermit(modelPermit({ entry_date: "2026-11-01", exit_date: "2026-11-01" })),
        )
      ).code,
    ).toBe(RequestErrorCode.InvalidDates);
    expect((await errorOf(createModelPermit(modelPermit({ exit_time: "07:00" })))).code).toBe(
      "invalid_request",
    );
    expect((await errorOf(createModelPermit(modelPermit({ purpose: "other" })))).code).toBe(
      "invalid_request",
    );

    tokenStore.set(null);
    await signIn(AHMED);
    expect((await errorOf(createModelPermit(modelPermit()))).code).toBe(
      RequestErrorCode.NoActiveSubscription,
    );
  });
});

describe("notifications (mock server)", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    at(NOV_2);
    resetAuthMock();
    resetStudentMock();
    resetRequestsMock();
    resetNotificationsMock();
  });
  afterEach(() => {
    vi.useRealTimers();
    tokenStore.set(null);
  });

  it("collects request answers, payments and announcements, and tracks what's read", async () => {
    await signIn(MARIAM);
    const before = await listNotifications();
    expect(before.unread_count).toBeGreaterThan(0);
    expect(before.items.some((item) => item.kind === NotificationKind.PaymentApproved)).toBe(true);
    expect(before.items.some((item) => item.kind === NotificationKind.BusDelayed)).toBe(true);
    // Oldest first never: the list is newest first.
    const times = before.items.map((item) => item.created_at);
    expect([...times].sort().reverse()).toEqual(times);

    const complaint = await createComplaint({
      category: "delay",
      line_id: "ln_07",
      happened_on: "2026-11-02",
      description: "The bus was 30 minutes late this morning.",
      attachments: [],
    });
    await officeActs(MARIAM, complaint.request_id, "resolve", { note: "We spoke to the company." });
    const after = await listNotifications({ unread_only: true });
    const answer = after.items.find((item) => item.link?.target === NotificationTarget.Complaint);
    expect(answer?.link?.id).toBe(complaint.request_id);
    expect(answer?.read_at).toBeNull();

    const marked = await markNotificationRead(answer?.notification_id ?? "");
    expect(marked.unread_count).toBe(after.unread_count - 1);
    expect((await markAllNotificationsRead()).unread_count).toBe(0);
    expect((await listNotifications()).unread_count).toBe(0);
  });
});
