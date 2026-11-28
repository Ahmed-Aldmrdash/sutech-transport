import { both, recordAudit, studentTarget } from "@/features/admin-system/mock-log";
import { AuditAction } from "@/features/admin-system/schema";
import { mockNameOf, requireMockActor, requireMockOffice } from "@/features/auth/mock-token";
import { localized } from "@/features/lines/mock-builders";
import { currentRequestsOf, toStudentRequest } from "@/features/requests/mock";
import {
  requestsOf,
  saveRequests,
  studentsWithRequests,
  type MockForward,
  type MockRequest,
} from "@/features/requests/mock-state";
import { ForwardTarget, RequestKind } from "@/features/requests/schema";
import { findMockStudentRecord } from "@/features/subscriptions/mock-desk-students";
import { ServerErrorCode } from "@/lib/api/errors";
import { MockHttpError, registerMock } from "@/lib/api/mock/mock-server";
import { Role } from "@/lib/auth/roles";
import {
  getForwardedComplaintEndpoint,
  listForwardedComplaintsEndpoint,
  replyToForwardedComplaintEndpoint,
} from "./api";
import { ForwardedErrorCode, type ForwardedComplaint } from "./forwarded-schema";

/** Mock only: HSE's and Registration's inbox of complaints the Transportation office sent on. */

const HTTP = { NotFound: 404, Conflict: 409 };
const OFFICES = [Role.Hse, Role.Registration];
const TARGET_OF: Partial<Record<Role, ForwardTarget>> = {
  [Role.Hse]: ForwardTarget.Hse,
  [Role.Registration]: ForwardTarget.Registration,
};

interface Found {
  studentId: string;
  request: MockRequest;
  forward: MockForward;
}

/** The forwards this role may see: its own, or HSE's and Registration's for the super admin. */
function forwardsFor(role: Role, now: number): Found[] {
  const target = TARGET_OF[role];
  return studentsWithRequests().flatMap((studentId) =>
    currentRequestsOf(studentId, now).flatMap((request) =>
      request.payload.kind !== RequestKind.Complaint
        ? []
        : (request.office?.forwards ?? [])
            .filter((forward) =>
              target ? forward.to === target : forward.to !== ForwardTarget.Guardian,
            )
            .map((forward) => ({ studentId, request, forward })),
    ),
  );
}

function findForward(role: Role, forwardId: string, now: number): Found {
  const found = forwardsFor(role, now).find((item) => item.forward.forwardId === forwardId);
  if (!found) throw new MockHttpError(HTTP.NotFound, ServerErrorCode.NotFound, "No such forward.");
  return found;
}

function toForwarded(found: Found, language: string, now: number): ForwardedComplaint {
  const { forward, request, studentId } = found;
  const student = findMockStudentRecord(studentId);
  const text = (value: { ar: string; en: string }) => localized(language, value.ar, value.en);
  return {
    forward_id: forward.forwardId,
    to: forward.to,
    request: toStudentRequest(request, language, now),
    student: {
      name: student ? localized(language, student.nameAr, student.nameEn) : studentId,
      identifier: student?.identifier ?? "",
      phone: student?.phone ?? "",
      faculty:
        student?.facultyAr && student.facultyEn
          ? localized(language, student.facultyAr, student.facultyEn)
          : null,
      level: student?.level ?? null,
    },
    office_note: forward.note,
    forwarded_by: text(forward.byName),
    forwarded_at: new Date(forward.at).toISOString(),
    reply: forward.reply
      ? {
          note: forward.reply.note,
          by_name: text(forward.reply.byName),
          at: new Date(forward.reply.at).toISOString(),
        }
      : null,
  };
}

registerMock(listForwardedComplaintsEndpoint, (_input, { token, language }) => {
  const { user } = requireMockOffice(token, OFFICES);
  const now = Date.now();
  const items = forwardsFor(user.role, now).sort((a, b) => {
    const aWaits = a.forward.reply === null;
    const bWaits = b.forward.reply === null;
    if (aWaits !== bWaits) return aWaits ? -1 : 1;
    return aWaits ? a.forward.at - b.forward.at : b.forward.at - a.forward.at;
  });
  return { items: items.map((item) => toForwarded(item, language, now)) };
});

registerMock(getForwardedComplaintEndpoint, ({ params }, { token, language }) => {
  const { user } = requireMockOffice(token, OFFICES);
  const now = Date.now();
  return toForwarded(findForward(user.role, params.forward_id, now), language, now);
});

registerMock(replyToForwardedComplaintEndpoint, ({ params, body }, { token, language }) => {
  const officer = requireMockActor(token, OFFICES);
  const now = Date.now();
  const found = findForward(officer.user.role, params.forward_id, now);
  if (found.forward.reply) {
    throw new MockHttpError(HTTP.Conflict, ForwardedErrorCode.AlreadyReplied, "Already replied.");
  }
  const reply = { note: body.note.trim(), at: now, byName: mockNameOf(officer) };
  saveRequests(
    found.studentId,
    requestsOf(found.studentId).map((item) =>
      item.requestId === found.request.requestId && item.office
        ? {
            ...item,
            office: {
              ...item.office,
              forwards: (item.office.forwards ?? []).map((forward) =>
                forward.forwardId === found.forward.forwardId ? { ...forward, reply } : forward,
              ),
            },
          }
        : item,
    ),
  );
  const student = findMockStudentRecord(found.studentId);
  recordAudit(
    officer,
    AuditAction.ForwardReplied,
    student ? studentTarget(student, found.request.reference) : both(found.request.reference),
    reply.note,
    now,
  );
  return toForwarded(findForward(officer.user.role, params.forward_id, now), language, now);
});
