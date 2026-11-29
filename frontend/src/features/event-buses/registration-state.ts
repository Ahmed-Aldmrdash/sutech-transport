import { findMockAccountById } from "@/features/auth/mock-accounts";
import { MOCK_SEATS_BY_BUS } from "@/features/lines/mock-builders";
import { addDays, cairoInstant, cairoNow, cairoOffsetOn } from "@/lib/api/mock/cairo-clock";
import { MockStorage, StoredMap } from "@/lib/api/mock/stored-map";
import { todayInCairo } from "@/lib/format";
import { allMockEvents, findMockEvent, type MockBusEvent, type Name } from "./mock-state";
import { RegistrationStatus } from "./registration-schema";
import { EventStatus } from "./schema";

/**
 * The mock server's memory of event registrations (meeting 2026-11-22). The Open Day seed has
 * registration open with a few students already in, so the demo always has one to join.
 */

export interface MockRegistrant {
  studentId: string;
  phone: string;
  note: string | null;
  at: number;
}

export interface MockRegistration {
  eventId: string;
  closesAt: number;
  places: number;
  openedAt: number;
  openedBy: Name;
  /** Set when the office closed it before the deadline. */
  closedAt: number | null;
  registrants: MockRegistrant[];
}

const registrations = new StoredMap<MockRegistration>(
  "sut.mock.eventRegistrations",
  MockStorage.Local,
);

const SEED_EVENT_ID = "evt_seed_2";
const SEED_STUDENTS = ["usr_student_3", "usr_student_4", "usr_student_5"];

function seedRegistrations(now: number): MockRegistration[] {
  const today = todayInCairo(new Date(now));
  const at = (day: string, clock: string) => cairoInstant(day, clock, cairoOffsetOn(day));
  const openedDay = addDays(today, -1);
  const event = findMockEvent(SEED_EVENT_ID, now);
  if (!event) return [];
  return [
    {
      eventId: SEED_EVENT_ID,
      closesAt: at(addDays(event.eventDate, -2), "20:00"),
      places: 60,
      openedAt: at(openedDay, "10:00"),
      openedBy: { ar: "كريم فتحي", en: "Karim Fathy" },
      closedAt: null,
      registrants: SEED_STUDENTS.map((studentId, index) => ({
        studentId,
        phone: findMockAccountById(studentId)?.phone ?? "01000001000",
        note: null,
        at: at(openedDay, `1${index + 1}:15`),
      })),
    },
  ];
}

export function allMockRegistrations(now = Date.now()): MockRegistration[] {
  const seeds = seedRegistrations(now).filter((seed) => !registrations.has(seed.eventId));
  return [...seeds, ...registrations.values()];
}

export function findMockRegistration(
  eventId: string,
  now = Date.now(),
): MockRegistration | undefined {
  return allMockRegistrations(now).find((item) => item.eventId === eventId);
}

export function saveMockRegistration(registration: MockRegistration): void {
  registrations.set(registration.eventId, registration);
}

/** Test helper: back to the seed. */
export function resetRegistrationsMock(): void {
  registrations.clear();
}

/** When the bus leaves: registration can't stay open after that. */
export function departureOf(event: MockBusEvent): number {
  return cairoInstant(event.eventDate, event.departsAt, cairoOffsetOn(event.eventDate));
}

export function placesMaxOf(event: MockBusEvent): number {
  return event.busesRequested * MOCK_SEATS_BY_BUS[event.busType];
}

/** Only a request still on (waiting for Abu El Hol or confirmed) takes students. */
export function isEventOn(event: MockBusEvent): boolean {
  return event.status === EventStatus.WaitingCompany || event.status === EventStatus.Confirmed;
}

export function isEventPast(event: MockBusEvent, now: number): boolean {
  return event.eventDate < cairoNow(new Date(now)).date;
}

export function statusOf(
  registration: MockRegistration,
  event: MockBusEvent,
  now: number,
): RegistrationStatus {
  if (
    !isEventOn(event) ||
    registration.closedAt !== null ||
    now >= registration.closesAt ||
    now >= departureOf(event)
  ) {
    return RegistrationStatus.Closed;
  }
  return registration.registrants.length >= registration.places
    ? RegistrationStatus.Full
    : RegistrationStatus.Open;
}

/** Each event with its registration, for the notifications. */
export function eventsWithRegistration(now = Date.now()) {
  const events = new Map(allMockEvents(now).map((event) => [event.eventId, event]));
  return allMockRegistrations(now).flatMap((registration) => {
    const event = events.get(registration.eventId);
    return event ? [{ event, registration }] : [];
  });
}
