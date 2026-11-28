import { recordAudit } from "@/features/admin-system/mock-log";
import { AuditAction } from "@/features/admin-system/schema";
import { findMockAccountById } from "@/features/auth/mock-accounts";
import { mockNameOf, requireMockActor, requireMockOffice } from "@/features/auth/mock-token";
import { localized } from "@/features/lines/mock-builders";
import { requireMockStudent } from "@/features/subscriptions/mock";
import { ServerErrorCode } from "@/lib/api/errors";
import { MockHttpError, registerMock } from "@/lib/api/mock/mock-server";
import { Role } from "@/lib/auth/roles";
import { findMockEvent, type MockBusEvent, type Name } from "./mock-state";
import {
  cancelEventRegistrationEndpoint,
  closeEventRegistrationEndpoint,
  getEventRegistrationEndpoint,
  listStudentEventsEndpoint,
  openEventRegistrationEndpoint,
  registerForEventEndpoint,
} from "./registration-api";
import {
  RegistrationErrorCode,
  RegistrationStatus,
  type OfficeRegistration,
  type RegistrationInfo,
  type StudentEvent,
} from "./registration-schema";
import {
  allMockRegistrations,
  departureOf,
  findMockRegistration,
  isEventOn,
  isEventPast,
  placesMaxOf,
  saveMockRegistration,
  statusOf,
  type MockRegistration,
} from "./registration-state";

const HTTP = { NotFound: 404, Conflict: 409, Unprocessable: 422 };
const OFFICE = [Role.Transport];

const iso = (time: number) => new Date(time).toISOString();

function fail(status: number, code: string, message: string): never {
  throw new MockHttpError(status, code, message);
}

function requireEvent(eventId: string, now: number): MockBusEvent {
  return (
    findMockEvent(eventId, now) ?? fail(HTTP.NotFound, ServerErrorCode.NotFound, "No such event.")
  );
}

function infoOf(registration: MockRegistration, event: MockBusEvent, now: number) {
  return {
    status: statusOf(registration, event, now),
    closes_at: iso(registration.closesAt),
    places: registration.places,
    registered_count: registration.registrants.length,
  } satisfies RegistrationInfo;
}

function eventTarget(event: MockBusEvent) {
  return {
    ar: `${event.title.ar} · ${event.eventDate}`,
    en: `${event.title.en} · ${event.eventDate}`,
  };
}

// ---------------------------------------------------------------------------------------------
// The Transportation office

function toOffice(
  event: MockBusEvent,
  canManage: boolean,
  language: string,
  now: number,
): OfficeRegistration {
  const registration = findMockRegistration(event.eventId, now) ?? null;
  return {
    registration: registration ? infoOf(registration, event, now) : null,
    places_max: placesMaxOf(event),
    can_open:
      !registration && isEventOn(event) && !isEventPast(event, now) && now < departureOf(event),
    can_manage: canManage,
    items: [...(registration?.registrants ?? [])]
      .sort((a, b) => a.at - b.at)
      .map((registrant) => {
        const user = findMockAccountById(registrant.studentId)?.user;
        return {
          student_id: registrant.studentId,
          name: user ? localized(language, user.name_ar ?? user.name, user.name) : "",
          identifier: user?.identifier ?? "",
          faculty: user?.faculty
            ? localized(language, user.faculty_ar ?? user.faculty, user.faculty)
            : null,
          level: user?.level ?? null,
          phone: registrant.phone,
          note: registrant.note,
          registered_at: iso(registrant.at),
        };
      }),
  };
}

registerMock(getEventRegistrationEndpoint, ({ params }, { token, language }) => {
  const account = requireMockOffice(token, OFFICE);
  const now = Date.now();
  const canManage = account.user.role === Role.Transport;
  return toOffice(requireEvent(params.event_id, now), canManage, language, now);
});

registerMock(openEventRegistrationEndpoint, ({ params, body }, { token, language }) => {
  const officer = requireMockActor(token, OFFICE);
  const now = Date.now();
  const event = requireEvent(params.event_id, now);
  if (findMockRegistration(event.eventId, now)) {
    fail(HTTP.Conflict, RegistrationErrorCode.AlreadyOpen, "Registration was already opened.");
  }
  if (!isEventOn(event) || isEventPast(event, now) || now >= departureOf(event)) {
    fail(HTTP.Conflict, RegistrationErrorCode.EventNotOpenable, "This event takes no students.");
  }
  if (body.places > placesMaxOf(event)) {
    fail(HTTP.Unprocessable, RegistrationErrorCode.PlacesInvalid, "More places than seats.");
  }
  const closesAt = Date.parse(body.closes_at);
  if (closesAt <= now || closesAt > departureOf(event)) {
    fail(
      HTTP.Unprocessable,
      RegistrationErrorCode.ClosesAtInvalid,
      "Pick a deadline before the bus leaves.",
    );
  }
  const opened: MockRegistration = {
    eventId: event.eventId,
    closesAt,
    places: body.places,
    openedAt: now,
    openedBy: mockNameOf(officer),
    closedAt: null,
    registrants: [],
  };
  saveMockRegistration(opened);
  recordAudit(officer, AuditAction.EventRegistrationOpened, eventTarget(event), null, now);
  return toOffice(event, true, language, now);
});

registerMock(closeEventRegistrationEndpoint, ({ params }, { token, language }) => {
  const officer = requireMockActor(token, OFFICE);
  const now = Date.now();
  const event = requireEvent(params.event_id, now);
  const registration = findMockRegistration(event.eventId, now);
  if (!registration || statusOf(registration, event, now) === RegistrationStatus.Closed) {
    fail(HTTP.Conflict, RegistrationErrorCode.RegistrationClosed, "Registration is closed.");
  }
  saveMockRegistration({ ...registration, closedAt: now });
  recordAudit(officer, AuditAction.EventRegistrationClosed, eventTarget(event), null, now);
  return toOffice(event, true, language, now);
});

// ---------------------------------------------------------------------------------------------
// Students

function toStudentEvent(
  event: MockBusEvent,
  registration: MockRegistration,
  studentId: string,
  language: string,
  now: number,
): StudentEvent {
  const text = (value: Name) => localized(language, value.ar, value.en);
  const mine = registration.registrants.find((item) => item.studentId === studentId);
  return {
    event_id: event.eventId,
    kind: event.kind,
    title: text(event.title),
    event_date: event.eventDate,
    departs_at: event.departsAt,
    returns_at: event.returnsAt,
    pickup: text(event.pickup),
    destination: text(event.destination),
    registration: infoOf(registration, event, now),
    my_registration: mine ? { registered_at: iso(mine.at), phone: mine.phone } : null,
  };
}

/** The event and its registration, as long as the student may see it. */
function requireOpenedEvent(eventId: string, now: number) {
  const event = requireEvent(eventId, now);
  const registration = findMockRegistration(eventId, now);
  if (!registration || !isEventOn(event) || isEventPast(event, now)) {
    fail(HTTP.NotFound, ServerErrorCode.NotFound, "No such event.");
  }
  return { event, registration };
}

registerMock(listStudentEventsEndpoint, (_input, { token, language }) => {
  const student = requireMockStudent(token);
  const now = Date.now();
  const items = allMockRegistrations(now).flatMap((registration) => {
    const event = findMockEvent(registration.eventId, now);
    if (!event || !isEventOn(event) || isEventPast(event, now)) return [];
    const mine = registration.registrants.some((item) => item.studentId === student.user.id);
    const status = statusOf(registration, event, now);
    if (!mine && status === RegistrationStatus.Closed) return [];
    return [toStudentEvent(event, registration, student.user.id, language, now)];
  });
  return {
    items: items.sort(
      (a, b) =>
        a.event_date.localeCompare(b.event_date) || a.departs_at.localeCompare(b.departs_at),
    ),
  };
});

registerMock(registerForEventEndpoint, ({ params, body }, { token, language }) => {
  const student = requireMockStudent(token);
  const now = Date.now();
  const { event, registration } = requireOpenedEvent(params.event_id, now);
  const studentId = student.user.id;
  if (registration.registrants.some((item) => item.studentId === studentId)) {
    fail(HTTP.Conflict, RegistrationErrorCode.AlreadyRegistered, "You're already registered.");
  }
  const status = statusOf(registration, event, now);
  if (status === RegistrationStatus.Closed) {
    fail(HTTP.Conflict, RegistrationErrorCode.RegistrationClosed, "Registration is closed.");
  }
  if (status === RegistrationStatus.Full) {
    fail(HTTP.Conflict, RegistrationErrorCode.EventFull, "Every place is taken.");
  }
  const note = body.note?.trim() || null;
  const updated: MockRegistration = {
    ...registration,
    registrants: [...registration.registrants, { studentId, phone: body.phone, note, at: now }],
  };
  saveMockRegistration(updated);
  return toStudentEvent(event, updated, studentId, language, now);
});

registerMock(cancelEventRegistrationEndpoint, ({ params }, { token, language }) => {
  const student = requireMockStudent(token);
  const now = Date.now();
  const { event, registration } = requireOpenedEvent(params.event_id, now);
  const studentId = student.user.id;
  if (!registration.registrants.some((item) => item.studentId === studentId)) {
    fail(HTTP.Conflict, RegistrationErrorCode.NotRegistered, "You aren't registered.");
  }
  if (statusOf(registration, event, now) === RegistrationStatus.Closed) {
    fail(HTTP.Conflict, RegistrationErrorCode.RegistrationClosed, "Registration is closed.");
  }
  const updated: MockRegistration = {
    ...registration,
    registrants: registration.registrants.filter((item) => item.studentId !== studentId),
  };
  saveMockRegistration(updated);
  return toStudentEvent(event, updated, studentId, language, now);
});
