import { z } from "zod";
import { clockTimeSchema } from "@/features/lines/schema";
import { isoDateTime } from "@/lib/api/iso-datetime";
import { EVENT_KINDS } from "./schema";

/**
 * Students sign up for the buses of a university event (meeting 2026-11-22): the Transportation
 * office opens registration with a deadline and a number of places (at most the seats it asked
 * Abu El Hol for), students register in the app, and the office sees the list and exports it.
 */

export const RegistrationStatus = {
  Open: "open",
  /** The deadline passed, the office closed it early, or the event was cancelled. */
  Closed: "closed",
  /** Every place is taken. */
  Full: "full",
} as const;
export type RegistrationStatus = (typeof RegistrationStatus)[keyof typeof RegistrationStatus];
const REGISTRATION_STATUSES = Object.values(RegistrationStatus) as [
  RegistrationStatus,
  ...RegistrationStatus[],
];

export const RegistrationErrorCode = {
  RegistrationClosed: "REGISTRATION_CLOSED",
  EventFull: "EVENT_FULL",
  AlreadyRegistered: "ALREADY_REGISTERED",
  NotRegistered: "NOT_REGISTERED",
  /** More places than the seats asked for, or fewer than already registered. */
  PlacesInvalid: "PLACES_INVALID",
  /** The deadline is in the past or after the event leaves. */
  ClosesAtInvalid: "CLOSES_AT_INVALID",
  /** Registration is already open (or was): it opens once. */
  AlreadyOpen: "REGISTRATION_ALREADY_OPEN",
  /** Only an upcoming event that isn't cancelled or declined takes registrations. */
  EventNotOpenable: "EVENT_NOT_OPENABLE",
} as const;
export type RegistrationErrorCode =
  (typeof RegistrationErrorCode)[keyof typeof RegistrationErrorCode];

export const REGISTRATION_NOTE_MAX_LENGTH = 300;

export const registrationInfoSchema = z.object({
  status: z.enum(REGISTRATION_STATUSES),
  /** The deadline (ISO, UTC). */
  closes_at: isoDateTime(),
  places: z.number().int().positive(),
  registered_count: z.number().int().nonnegative(),
});
export type RegistrationInfo = z.infer<typeof registrationInfoSchema>;

/** One student on the office's list. */
export const registrantSchema = z.object({
  student_id: z.string(),
  name: z.string(),
  identifier: z.string(),
  faculty: z.string().nullable(),
  level: z.number().int().nullable(),
  phone: z.string(),
  note: z.string().nullable(),
  registered_at: isoDateTime(),
});
export type Registrant = z.infer<typeof registrantSchema>;

export const officeRegistrationSchema = z.object({
  /** Null until the office opens registration. */
  registration: registrationInfoSchema.nullable(),
  /** The most places the office may offer: the seats it asked Abu El Hol for. */
  places_max: z.number().int().positive(),
  /** Whether it may be opened now (upcoming, not cancelled or declined, not opened yet). */
  can_open: z.boolean(),
  /** Whether the caller may open or close it: the super admin only looks. */
  can_manage: z.boolean(),
  /** Oldest first. */
  items: z.array(registrantSchema),
});
export type OfficeRegistration = z.infer<typeof officeRegistrationSchema>;

export const openRegistrationBodySchema = z.object({
  closes_at: isoDateTime(),
  places: z.number().int().positive(),
});
export type OpenRegistrationBody = z.infer<typeof openRegistrationBodySchema>;

/** An event as a student sees it: when, where from, where to, and their place. */
export const studentEventSchema = z.object({
  event_id: z.string(),
  kind: z.enum(EVENT_KINDS),
  title: z.string(),
  event_date: z.iso.date(),
  departs_at: clockTimeSchema,
  returns_at: clockTimeSchema.nullable(),
  pickup: z.string(),
  destination: z.string(),
  registration: registrationInfoSchema,
  my_registration: z.object({ registered_at: isoDateTime(), phone: z.string() }).nullable(),
});
export type StudentEvent = z.infer<typeof studentEventSchema>;
export const studentEventListSchema = z.object({ items: z.array(studentEventSchema) });

export const registerBodySchema = z.object({
  phone: z.string().regex(/^01[0125]\d{8}$/),
  note: z.string().trim().max(REGISTRATION_NOTE_MAX_LENGTH).nullable(),
});
export type RegisterBody = z.infer<typeof registerBodySchema>;
