import { MockStorage, StoredMap } from "@/lib/api/mock/stored-map";
import { DESK_SEED_REQUESTS } from "./mock-desk-requests";
import { RequestKind } from "./schema";
import type {
  ComplaintCategory,
  ForwardTarget,
  LineChangeDuration,
  ModelPurpose,
  RefundReason,
  RequestStatus,
} from "./schema";

/**
 * The mock offices' memory of each student's requests, in localStorage so a demo continues
 * where it stopped. The Transportation office and finance open and answer them on their own
 * pages (request desk); nothing is decided by a timer. Only the mock uses this.
 */

/** The office's answer: approved or rejected (line change, refund, permit), or resolved. */
export type MockDecision =
  typeof RequestStatus.Approved | typeof RequestStatus.Rejected | typeof RequestStatus.Resolved;

export interface MockText {
  ar: string;
  en: string;
}

export interface MockAttachment {
  attachmentId: string;
  fileName: string;
  contentType: string;
  sizeBytes: number;
}

export interface MockLineChangePayload {
  kind: typeof RequestKind.LineChange;
  fromLineId: string;
  toLineId: string;
  toStopOrder: number;
  duration: LineChangeDuration;
  startsOn: string;
  endsOn: string | null;
  reason: string;
  studentPhone: string;
  guardianName: string;
  guardianPhone: string;
}

export interface MockRefundPayload {
  kind: typeof RequestKind.Refund;
  subscriptionId: string;
  reason: RefundReason;
  explanation: string;
  paidPiasters: number;
  deductionPercent: number;
  estimatedRefundPiasters: number | null;
  guardianName: string;
  guardianPhone: string;
  attachments: MockAttachment[];
}

export interface MockComplaintPayload {
  kind: typeof RequestKind.Complaint;
  category: ComplaintCategory;
  lineId: string | null;
  happenedOn: string;
  description: string;
  attachments: MockAttachment[];
}

export interface MockModelPermitPayload {
  kind: typeof RequestKind.ModelPermit;
  /** The student's details as printed on the permit, kept as they were on the day. */
  student: {
    name: MockText;
    universityId: string;
    faculty: MockText | null;
    level: number | null;
  };
  /** The bus is the student's own line at the time of the request. */
  lineId: string;
  material: string;
  dimensions: string;
  purpose: ModelPurpose;
  purposeOther: string | null;
  destination: string;
  entryDate: string;
  entryTime: string;
  exitDate: string;
  exitTime: string;
  supervisorName: string;
}

export type MockRequestPayload =
  MockLineChangePayload | MockRefundPayload | MockComplaintPayload | MockModelPermitPayload;

/**
 * The guardian's answer to a line change. Requests saved before this step existed have none,
 * and count as already sent to the office.
 */
export interface MockGuardianStep {
  /**
   * False when no guardian account follows the student: then nothing waits for an answer and
   * the office calls the guardian (see guardianStepOf).
   */
  hasAccount: boolean;
  decidedAt: number | null;
  approved: boolean;
  note: string | null;
}

/** What the office did: who opened the request, and who answered it, with their notes. */
export interface MockOfficeStep {
  openedAt: number;
  openedBy: MockText;
  /** Shown to the student, e.g. "Bring the original receipt to A039". */
  openNote: MockText | null;
  decidedAt: number | null;
  decidedBy: MockText | null;
  decision: MockDecision | null;
  /** The answer the student reads. */
  note: MockText | null;
  /** An approved refund: the amount to pay back. */
  refundPiasters: number | null;
  /** A complaint the Transportation office forwarded (optional: older stored requests). */
  forwards?: MockForward[];
  /** A resolved complaint the office acted on: the guardian is told what was done. */
  actionTaken?: boolean;
}

/** A complaint sent on to Registration, HSE or the guardian, and their reply. */
export interface MockForward {
  forwardId: string;
  to: ForwardTarget;
  note: string;
  at: number;
  byName: MockText;
  reply: { note: string; at: number; byName: MockText } | null;
}

/** The language a student wrote a request in: the office answers in it. */
export type MockLanguage = "ar" | "en";

export function mockLanguageOf(acceptLanguage: string): MockLanguage {
  return acceptLanguage === "en" ? "en" : "ar";
}

export interface MockRequest {
  requestId: string;
  reference: string;
  submittedAt: number;
  /** The student's language when sending it. Missing on older saved requests: Arabic. */
  language?: MockLanguage;
  withdrawnAt: number | null;
  /** Null until an office member opens it. */
  office?: MockOfficeStep | null;
  /** Set once the decision's effect (e.g. moving the booking) has been applied. */
  appliedAt: number | null;
  /** Set for a line change: it waits for the guardian before the office sees it. */
  guardian?: MockGuardianStep | null;
  payload: MockRequestPayload;
}

const requests = new StoredMap<MockRequest[]>("sut.mock.requests", MockStorage.Local);

/** Seif had a delay on line 7 in October, which the office answered. */
const SEED_REQUESTS: Record<string, MockRequest[]> = {
  usr_student_2: [
    {
      requestId: "req_seed_2",
      reference: "REQ-2026-0017",
      submittedAt: Date.parse("2026-10-14T06:10:00Z"),
      withdrawnAt: null,
      office: {
        openedAt: Date.parse("2026-10-14T07:30:00Z"),
        openedBy: { ar: "كريم فتحي", en: "Karim Fathy" },
        openNote: null,
        decidedAt: Date.parse("2026-10-15T09:10:00Z"),
        decidedBy: { ar: "كريم فتحي", en: "Karim Fathy" },
        decision: "resolved",
        refundPiasters: null,
        note: {
          ar:
            "تواصلنا مع شركة أبو الهول، وتبيّن أن التأخير كان بسبب عطل في الحافلة. استُبدلت الحافلة ومنذ ذلك اليوم " +
            "يصل الخط في موعده. نعتذر عن التأخير.",
          en:
            "We spoke to Abu El Hol: the delay was a breakdown. The bus was replaced and the line " +
            "has been on time since. Sorry for the delay.",
        },
      },
      appliedAt: null,
      payload: {
        kind: "complaint",
        category: "delay",
        lineId: "ln_07",
        happenedOn: "2026-10-13",
        description: "وصلت الحافلة إلى الجامعة الساعة 9:40 وفاتتني المحاضرة الأولى.",
        attachments: [],
      },
    },
  ],
};

Object.assign(SEED_REQUESTS, DESK_SEED_REQUESTS);

export function requestsOf(userId: string): MockRequest[] {
  return requests.get(userId) ?? SEED_REQUESTS[userId] ?? [];
}

/** Every student with a request, stored or seeded (the office queues read them all). */
export function studentsWithRequests(): string[] {
  return [...new Set([...requests.keys(), ...Object.keys(SEED_REQUESTS)])];
}

export function saveRequests(userId: string, list: MockRequest[]): void {
  requests.set(userId, list);
}

/**
 * The office merged lines: a line change asking for a stop that moved now asks for it where
 * it went. `newPlaceOf` answers null for stops that didn't move.
 */
export function moveRequestStops(
  newPlaceOf: (lineId: string, order: number) => { lineId: string; stopOrder: number } | null,
): void {
  for (const userId of studentsWithRequests()) {
    let changed = false;
    const list = requestsOf(userId).map((request) => {
      const { payload } = request;
      if (payload.kind !== RequestKind.LineChange) return request;
      const place = newPlaceOf(payload.toLineId, payload.toStopOrder);
      if (!place) return request;
      changed = true;
      const moved = { toLineId: place.lineId, toStopOrder: place.stopOrder };
      return { ...request, payload: { ...payload, ...moved } };
    });
    if (changed) saveRequests(userId, list);
  }
}

/** Request numbers continue from the seeded ones, like a real counter. */
const FIRST_REFERENCE_NUMBER = 42;
const REFERENCE_DIGITS = 4;
const REFERENCE_PATTERN = /^REQ-\d{4}-(\d+)$/;

/**
 * One counter for the whole office, like the server's sequence: two students never get the
 * same number, whoever sends first.
 */
export function nextReference(): string {
  let highest = FIRST_REFERENCE_NUMBER - 1;
  const lists = [...requests.values(), ...Object.values(SEED_REQUESTS)];
  for (const item of lists.flat()) {
    const match = REFERENCE_PATTERN.exec(item.reference);
    if (match) highest = Math.max(highest, Number(match[1]));
  }
  const number = Math.max(highest + 1, FIRST_REFERENCE_NUMBER);
  return `REQ-2026-${String(number).padStart(REFERENCE_DIGITS, "0")}`;
}

/** Test helper: forget every request. */
export function resetRequestsMock(): void {
  requests.clear();
}
