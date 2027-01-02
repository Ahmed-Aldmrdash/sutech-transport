import { z } from "zod";
import { fileUrl } from "@/lib/api/file-url";
import { isoDateTime } from "@/lib/api/iso-datetime";
import { busTypeSchema, clockTimeSchema } from "@/features/lines/schema";

/**
 * Bookings decide buses (Ahmed, 2 Jan 2027). The office opens seats per line and students book
 * a stop; then the office picks the buses from the bookings: how many of each type, the stops
 * each bus serves, and its driver and supervisors. Abu El Hol sends the buses and drivers the
 * office asks for. Students see the line and their stop only, and their bus from the day the
 * university sets.
 */

const count = z.number().int().nonnegative();
const id = z.string().min(1);

export const PlanningErrorCode = {
  SeatsBelowBooked: "SEATS_BELOW_BOOKED",
  BusOnAnotherLine: "BUS_ON_ANOTHER_LINE",
  SupervisorOnAnotherBus: "SUPERVISOR_ON_ANOTHER_BUS",
  NotASupervisor: "NOT_A_SUPERVISOR",
  StopNotOnLine: "STOP_NOT_ON_LINE",
  BusNotOnLine: "BUS_NOT_ON_LINE",
  PhoneTaken: "PHONE_TAKEN",
  NotYourTurn: "NOT_YOUR_TURN",
  FleetRequestClosed: "FLEET_REQUEST_CLOSED",
  FleetRequestNotAgreed: "FLEET_REQUEST_NOT_AGREED",
  EnoughBusesOfType: "ENOUGH_BUSES_OF_TYPE",
  PlateTaken: "PLATE_TAKEN",
  ReasonRequired: "REASON_REQUIRED",
  AlreadyReviewed: "ALREADY_REVIEWED",
  NoBusesAsked: "NO_BUSES_ASKED",
} as const;
export type PlanningErrorCode = (typeof PlanningErrorCode)[keyof typeof PlanningErrorCode];

/** How a licence or an inspection stands against the term. */
export const ExpiryState = {
  Ok: "ok",
  /** Ends before the term does: the office decides. */
  ExpiresInTerm: "expires_in_term",
  Expired: "expired",
  Missing: "missing",
} as const;
export const expirySchema = z.enum([
  ExpiryState.Ok,
  ExpiryState.ExpiresInTerm,
  ExpiryState.Expired,
  ExpiryState.Missing,
]);
export type ExpiryStateValue = z.infer<typeof expirySchema>;

export const busCountSchema = z.object({ bus_type: busTypeSchema, count: count });
export type BusCount = z.infer<typeof busCountSchema>;

// ---- Term settings ----
export const termSettingsSchema = z.object({
  term_id: id,
  name: z.string(),
  starts_on: z.iso.date(),
  ends_on: z.iso.date(),
  fee_piasters: count,
  bus_details_from: z.iso.date().nullable(),
  bus_details_visible: z.boolean(),
});
export type TermSettings = z.infer<typeof termSettingsSchema>;

export const termSettingsBodySchema = z.object({
  fee_piasters: count.optional(),
  bus_details_from: z.iso.date().nullable().optional(),
});
export type TermSettingsBody = z.infer<typeof termSettingsBodySchema>;

// ---- Terms: the list, and starting the next one ----
export const TermSeason = { Fall: "fall", Spring: "spring", Summer: "summer" } as const;
export type TermSeason = (typeof TermSeason)[keyof typeof TermSeason];

export const TermErrorCode = {
  DatesInvalid: "TERM_DATES_INVALID",
  Exists: "TERM_EXISTS",
} as const;
export type TermErrorCode = (typeof TermErrorCode)[keyof typeof TermErrorCode];

export const termItemSchema = z.object({
  term_id: id,
  name: z.string(),
  /** In the page language: "فصل ربيع 2027". */
  label: z.string(),
  starts_on: z.iso.date(),
  ends_on: z.iso.date(),
  is_current: z.boolean(),
  fee_piasters: count.nullable(),
  /** Bookings the term had (active and finished). */
  riders: count,
  active_riders: count,
  booking_opened_at: isoDateTime().nullable(),
  booking_closes_at: isoDateTime().nullable(),
});
export type TermItem = z.infer<typeof termItemSchema>;
export const termsSchema = z.object({ items: z.array(termItemSchema) });
export type Terms = z.infer<typeof termsSchema>;

export const startTermBodySchema = z.object({
  season: z.enum(TermSeason),
  year: z.number().int().min(2024).max(2100),
  starts_on: z.iso.date(),
  ends_on: z.iso.date(),
  /** Left out: the current term's fee carries over. */
  fee_piasters: count.optional(),
  bus_details_from: z.iso.date().optional(),
});
export type StartTermBody = z.infer<typeof startTermBodySchema>;

export const startedTermSchema = z.object({
  term_id: id,
  name: z.string(),
  label: z.string(),
  /** The last term's bookings that were closed. */
  closed_bookings: count,
  /** Students told they can renew. */
  riders_notified: count,
});
export type StartedTerm = z.infer<typeof startedTermSchema>;

// ---- A line's buses ----
const personSchema = z.object({
  user_id: id,
  identifier: z.string(),
  name: z.string(),
  phone: z.string(),
});

export const lineBusSchema = z.object({
  assignment_id: id,
  /** Bus 1, bus 2... on this line, in the order the office added them. */
  number: z.number().int().positive(),
  bus: z
    .object({
      bus_id: id,
      plate: z.string(),
      bus_type: busTypeSchema,
      seats: count,
      inspection: expirySchema,
    })
    .nullable(),
  driver: z
    .object({ driver_id: id, name: z.string(), phone: z.string(), license: expirySchema })
    .nullable(),
  supervisors: z.array(personSchema),
  /** The stops this bus picks up from; null means every stop of the line. */
  stop_ids: z.array(id).nullable(),
  riders: count,
  over_capacity: z.boolean(),
});
export type LineBus = z.infer<typeof lineBusSchema>;

export const lineBusesSchema = z.object({
  line: z.object({ line_id: id, code: z.string(), name: z.string() }),
  seats: count,
  booked: count,
  bus_seats: count,
  /** Bus seats minus booked students: below zero means more students than bus seats. */
  leftover_seats: z.number().int(),
  stops: z.array(
    z.object({
      stop_id: id,
      order: z.number().int().positive(),
      name: z.string(),
      pickup_time: clockTimeSchema.nullable(),
      booked: count,
    }),
  ),
  buses: z.array(lineBusSchema),
  students: z.array(
    z.object({
      subscription_id: id,
      student_id: id,
      name: z.string(),
      identifier: z.string(),
      status: z.string(),
      stop_id: id.nullable(),
      stop_name: z.string(),
      stop_order: z.number().int().nullable(),
      pickup_time: clockTimeSchema.nullable(),
      assignment_id: id.nullable(),
      /** The office chose this bus by hand (otherwise the system placed them by stop). */
      manual: z.boolean(),
    }),
  ),
  unplaced: count,
  /** After a change: how many students were told of their new bus or driver. */
  notified: count.optional(),
  /** A driver taken from another line: that line's code. */
  driver_moved_from: z.string().nullable().optional(),
});
export type LineBuses = z.infer<typeof lineBusesSchema>;

export const lineParamsSchema = z.object({ line_id: id });
export const assignmentParamsSchema = z.object({ assignment_id: id });
export const subscriptionParamsSchema = z.object({ subscription_id: id });

export const addLineBusBodySchema = z.object({
  bus_id: id,
  driver_id: id.optional(),
  supervisor_ids: z.array(id).max(4).optional(),
  stop_ids: z.array(id).nullable().optional(),
});
export type AddLineBusBody = z.infer<typeof addLineBusBodySchema>;

export const updateAssignmentBodySchema = z.object({
  line_id: id.optional(),
  bus_id: id.optional(),
  driver_id: id.nullable().optional(),
  supervisor_ids: z.array(id).max(4).optional(),
  stop_ids: z.array(id).nullable().optional(),
});
export type UpdateAssignmentBody = z.infer<typeof updateAssignmentBodySchema>;

export const studentBusBodySchema = z.object({ assignment_id: id.nullable() });
export type StudentBusBody = z.infer<typeof studentBusBodySchema>;

// ---- Line seats and times ----
export const lineSettingsBodySchema = z.object({
  total_seats: count.optional(),
  morning_departure_time: clockTimeSchema.nullable().optional(),
  return_departure_time: clockTimeSchema.nullable().optional(),
  stop_times: z.array(z.object({ stop_id: id, pickup_time: clockTimeSchema })).optional(),
});
export type LineSettingsBody = z.infer<typeof lineSettingsBodySchema>;

/** The line as the PATCH answers it (only what this page reads). */
export const lineSettingsSchema = z.object({
  line_id: id,
  code: z.string(),
  seats_total: count,
  return_departure_time: clockTimeSchema.nullable(),
});
export type LineSettings = z.infer<typeof lineSettingsSchema>;

// ---- Planning ----
export const planningLineSchema = z.object({
  line: z.object({ line_id: id, code: z.string(), name: z.string() }),
  seats: count,
  booked: count,
  seats_left: count,
  by_stop: z.array(
    z.object({ stop_id: id, order: z.number().int().positive(), name: z.string(), booked: count }),
  ),
  suggested: z.array(busCountSchema),
  suggested_seats: count,
  /** The office's own mix; null means the suggestion stands. */
  plan: z.array(busCountSchema).nullable(),
  plan_seats: count,
  leftover_seats: z.number().int(),
  buses_now: count,
});
export type PlanningLine = z.infer<typeof planningLineSchema>;

export const planningSchema = z.object({
  lines: z.array(planningLineSchema),
  totals: z.object({
    booked: count,
    seats: count,
    by_type: z.array(busCountSchema),
    bus_seats: count,
  }),
});
export type Planning = z.infer<typeof planningSchema>;

export const busPlanBodySchema = z.object({ items: z.array(busCountSchema).nullable() });
export type BusPlanBody = z.infer<typeof busPlanBodySchema>;

// ---- Supervisors ----
export const supervisorsSchema = z.object({
  items: z.array(
    personSchema.extend({
      on_bus: z.object({ assignment_id: id, line_code: z.string(), plate: z.string() }).nullable(),
    }),
  ),
});
export type Supervisors = z.infer<typeof supervisorsSchema>;

export const supervisorBodySchema = z.object({
  name_ar: z.string().trim().min(2).max(60),
  name_en: z.string().trim().max(60).optional(),
  phone: z.string().regex(/^01[0125]\d{8}$/),
});
export type SupervisorBody = z.infer<typeof supervisorBodySchema>;

// ---- The term's bus request with Abu El Hol ----
export const FleetRequestStatus = {
  /** The office sent or changed it: Abu El Hol answers. */
  WaitingCompany: "waiting_company",
  /** Abu El Hol answered with other numbers: the office answers. */
  WaitingOffice: "waiting_office",
  Agreed: "agreed",
  Cancelled: "cancelled",
} as const;
export const fleetRequestStatusSchema = z.enum([
  FleetRequestStatus.WaitingCompany,
  FleetRequestStatus.WaitingOffice,
  FleetRequestStatus.Agreed,
  FleetRequestStatus.Cancelled,
]);
export type FleetRequestStatusValue = z.infer<typeof fleetRequestStatusSchema>;

export const FleetUnitStatus = {
  Submitted: "submitted",
  Approved: "approved",
  Rejected: "rejected",
} as const;
const fleetUnitStatusSchema = z.enum([
  FleetUnitStatus.Submitted,
  FleetUnitStatus.Approved,
  FleetUnitStatus.Rejected,
]);

export const fleetUnitSchema = z.object({
  unit_id: id,
  bus_type: busTypeSchema,
  plate: z.string(),
  inspection_expires_on: z.iso.date().nullable(),
  inspection: expirySchema,
  bus_license_photo_url: fileUrl().nullable(),
  bus_photo_url: fileUrl().nullable(),
  driver: z.object({
    name_ar: z.string(),
    name_en: z.string().nullable(),
    phone: z.string(),
    /** Only the transport office, the super admin and Abu El Hol see it. */
    national_id: z.string().nullable(),
    license_number: z.string().nullable(),
    license_expires_on: z.iso.date().nullable(),
    license: expirySchema,
    photo_url: fileUrl().nullable(),
    license_photo_url: fileUrl().nullable(),
  }),
  status: fleetUnitStatusSchema,
  rejection_reason: z.string().nullable(),
  replaces_unit_id: id.nullable(),
  bus_id: id.nullable(),
  submitted_at: isoDateTime(),
  reviewed_at: isoDateTime().nullable(),
});
export type FleetUnit = z.infer<typeof fleetUnitSchema>;

const fleetStepSchema = z.object({
  by: z.enum(["office", "company"]),
  action: z.enum(["sent", "accept", "counter", "cancel"]),
  items: z.array(busCountSchema).nullable(),
  note: z.string().nullable(),
  by_name: z.string(),
  at: isoDateTime(),
});
export type FleetStep = z.infer<typeof fleetStepSchema>;

export const fleetRequestSchema = z.object({
  request_id: id,
  reference: z.string(),
  status: fleetRequestStatusSchema,
  items: z.array(busCountSchema),
  needed_by: z.iso.date().nullable(),
  note: z.string().nullable(),
  history: z.array(fleetStepSchema),
  created_at: isoDateTime(),
  /** The viewer's side has to answer now. */
  your_turn: z.boolean(),
  units: z.array(fleetUnitSchema),
  /** Once agreed: per bus type, how many were agreed and how many Abu El Hol sent so far. */
  units_needed: z.array(busCountSchema.extend({ offered: count })),
});
export type FleetRequest = z.infer<typeof fleetRequestSchema>;

export const fleetRequestsSchema = z.object({
  items: z.array(
    z.object({
      request_id: id,
      reference: z.string(),
      status: fleetRequestStatusSchema,
      items: z.array(busCountSchema),
      needed_by: z.iso.date().nullable(),
      created_at: isoDateTime(),
      your_turn: z.boolean(),
      units_waiting_review: count,
    }),
  ),
});
export type FleetRequests = z.infer<typeof fleetRequestsSchema>;

export const fleetRequestParamsSchema = z.object({ request_id: id });
export const fleetUnitParamsSchema = z.object({ unit_id: id });

export const fleetRequestBodySchema = z.object({
  items: z.array(busCountSchema).min(1),
  needed_by: z.iso.date().optional(),
  note: z.string().max(500).optional(),
});
export type FleetRequestBody = z.infer<typeof fleetRequestBodySchema>;

export const fleetReplyBodySchema = z.object({
  action: z.enum(["accept", "counter", "cancel"]),
  items: z.array(busCountSchema).optional(),
  note: z.string().max(500).optional(),
});
export type FleetReplyBody = z.infer<typeof fleetReplyBodySchema>;

const fileSchema = z.object({
  file_name: z.string().max(255),
  content_type: z.string(),
  data_base64: z.string(),
});
export type UploadFile = z.infer<typeof fileSchema>;

export const fleetUnitBodySchema = z.object({
  bus_type: busTypeSchema,
  plate: z.string().trim().min(2).max(20),
  inspection_expires_on: z.iso.date(),
  bus_license_photo: fileSchema,
  bus_photo: fileSchema,
  driver_name_ar: z.string().trim().min(2).max(60),
  driver_name_en: z.string().trim().max(60).optional(),
  driver_phone: z.string().regex(/^01[0125]\d{8}$/),
  driver_national_id: z.string().regex(/^\d{14}$/),
  driver_license_number: z.string().max(50).optional(),
  driver_license_expires_on: z.iso.date(),
  driver_photo: fileSchema,
  driver_license_photo: fileSchema,
  replaces_unit_id: id.optional(),
});
export type FleetUnitBody = z.infer<typeof fleetUnitBodySchema>;

export const fleetReviewBodySchema = z.object({
  decision: z.enum(["approve", "reject"]),
  reason: z.string().max(300).optional(),
});
export type FleetReviewBody = z.infer<typeof fleetReviewBodySchema>;
