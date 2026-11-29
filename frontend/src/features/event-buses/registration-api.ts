import { callEndpoint, type RequestOptions } from "@/lib/api/client";
import { HttpMethod, defineEndpoint } from "@/lib/api/endpoint";
import { Role } from "@/lib/auth/roles";
import {
  officeRegistrationSchema,
  openRegistrationBodySchema,
  registerBodySchema,
  studentEventListSchema,
  studentEventSchema,
  type OfficeRegistration,
  type OpenRegistrationBody,
  type RegisterBody,
  type StudentEvent,
} from "./registration-schema";
import { eventParamsSchema } from "./schema";

const TAG = "event-buses";

export const getEventRegistrationEndpoint = defineEndpoint({
  id: "events.getRegistration",
  method: HttpMethod.Get,
  path: "/admin/events/{event_id}/registration",
  summary:
    "The event's student registration: status (open / closed / full), deadline, places and " +
    "the registered students (name, university ID, faculty, mobile), oldest first.",
  tag: TAG,
  access: [Role.SuperAdmin, Role.Transport],
  params: eventParamsSchema,
  response: officeRegistrationSchema,
});

export const openEventRegistrationEndpoint = defineEndpoint({
  id: "events.openRegistration",
  method: HttpMethod.Post,
  path: "/admin/events/{event_id}/registration",
  summary:
    "Opens registration once, for an upcoming event that isn't cancelled or declined, with a " +
    "deadline (before the bus leaves) and places (at most seats_requested). Every student gets " +
    "an event_registration notification. Errors: REGISTRATION_ALREADY_OPEN (409), " +
    "EVENT_NOT_OPENABLE (409), PLACES_INVALID (422), CLOSES_AT_INVALID (422), NOT_FOUND (404).",
  tag: TAG,
  access: [Role.Transport],
  idempotent: true,
  params: eventParamsSchema,
  body: openRegistrationBodySchema,
  response: officeRegistrationSchema,
});

export const closeEventRegistrationEndpoint = defineEndpoint({
  id: "events.closeRegistration",
  method: HttpMethod.Post,
  path: "/admin/events/{event_id}/registration/close",
  summary:
    "Closes registration before its deadline. It also closes by itself at the deadline, when " +
    "the places are taken (full) and when the event is cancelled (registered students are " +
    "notified). Errors: REGISTRATION_CLOSED (409), NOT_FOUND (404).",
  tag: TAG,
  access: [Role.Transport],
  idempotent: true,
  params: eventParamsSchema,
  response: officeRegistrationSchema,
});

export const listStudentEventsEndpoint = defineEndpoint({
  id: "events.listForStudent",
  method: HttpMethod.Get,
  path: "/student/events",
  summary:
    "Upcoming events the student can register for (registration open) or is registered for, " +
    "soonest first. Any student may register, with or without a line.",
  tag: TAG,
  access: [Role.Student],
  response: studentEventListSchema,
});

export const registerForEventEndpoint = defineEndpoint({
  id: "events.register",
  method: HttpMethod.Post,
  path: "/student/events/{event_id}/registration",
  summary:
    "The student takes a place, with a mobile to reach them and an optional note. Once per " +
    "event. Errors: REGISTRATION_CLOSED (409), EVENT_FULL (409), ALREADY_REGISTERED (409), " +
    "NOT_FOUND (404).",
  tag: TAG,
  access: [Role.Student],
  idempotent: true,
  params: eventParamsSchema,
  body: registerBodySchema,
  response: studentEventSchema,
});

export const cancelEventRegistrationEndpoint = defineEndpoint({
  id: "events.unregister",
  method: HttpMethod.Delete,
  path: "/student/events/{event_id}/registration",
  summary:
    "The student gives the place back, until the deadline. Errors: NOT_REGISTERED (409), " +
    "REGISTRATION_CLOSED (409, after the deadline), NOT_FOUND (404).",
  tag: TAG,
  access: [Role.Student],
  idempotent: true,
  params: eventParamsSchema,
  response: studentEventSchema,
});

const byEvent = (eventId: string) => ({ params: { event_id: eventId } });

export function getEventRegistration(eventId: string, options?: RequestOptions) {
  return callEndpoint(getEventRegistrationEndpoint, byEvent(eventId), options);
}

export function openEventRegistration(
  eventId: string,
  body: OpenRegistrationBody,
  options?: RequestOptions,
): Promise<OfficeRegistration> {
  return callEndpoint(openEventRegistrationEndpoint, { ...byEvent(eventId), body }, options);
}

export function closeEventRegistration(
  eventId: string,
  options?: RequestOptions,
): Promise<OfficeRegistration> {
  return callEndpoint(closeEventRegistrationEndpoint, byEvent(eventId), options);
}

export function listStudentEvents(options?: RequestOptions) {
  return callEndpoint(listStudentEventsEndpoint, {}, options);
}

export function registerForEvent(
  eventId: string,
  body: RegisterBody,
  options?: RequestOptions,
): Promise<StudentEvent> {
  return callEndpoint(registerForEventEndpoint, { ...byEvent(eventId), body }, options);
}

export function cancelEventRegistration(
  eventId: string,
  options?: RequestOptions,
): Promise<StudentEvent> {
  return callEndpoint(cancelEventRegistrationEndpoint, byEvent(eventId), options);
}

export const eventRegistrationEndpoints = [
  getEventRegistrationEndpoint,
  openEventRegistrationEndpoint,
  closeEventRegistrationEndpoint,
  listStudentEventsEndpoint,
  registerForEventEndpoint,
  cancelEventRegistrationEndpoint,
];
