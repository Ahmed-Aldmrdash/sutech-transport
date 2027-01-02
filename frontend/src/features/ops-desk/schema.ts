import { z } from "zod";
import { PHONE_PATTERN } from "@/features/admin-system/schema";
import { STANDINGS } from "@/features/discipline/schema";
import { isoDateTime } from "@/lib/api/iso-datetime";
import { riderCountsSchema, riderSchema } from "@/features/crew/schema";
import { fleetSchema } from "@/features/event-buses/schema";
import {
  busTypeSchema,
  clockTimeSchema,
  geoPointSchema,
  lineSummarySchema,
} from "@/features/lines/schema";
import { RequestKind, requestStatusSchema } from "@/features/requests/schema";
import { sgOverviewSchema } from "@/features/sg-office/schema";
import { SubscriptionStatus } from "@/features/subscriptions/schema";

/**
 * The Transportation office's own operations pages: the day at a glance with what waits for
 * the office, every bus on one map, the lines and their students, who rode, the students, and
 * the buses and drivers. All read-only except changing a trip's bus or driver, which reuses
 * the emergencies desk's replacement, and adding, deleting and merging lines.
 */

const count = z.number().int().nonnegative();

export const OpsErrorCode = {
  /** The day is in the future or more than 31 days back. */
  DateInvalid: "DATE_INVALID",
  LineNotFound: "LINE_NOT_FOUND",
  StudentNotFound: "STUDENT_NOT_FOUND",
  /** Another line already has this code. */
  LineCodeTaken: "LINE_CODE_TAKEN",
  /** The line still has subscribers: merge them into another line first. */
  LineHasSubscribers: "LINE_HAS_SUBSCRIBERS",
  /** A line can't be merged into itself. */
  SameLine: "SAME_LINE",
  /** The stop times of a line must increase from one stop to the next. */
  StopsNotInOrder: "STOPS_NOT_IN_ORDER",
  /** A partial merge needs at least one stop chosen. */
  NoStopsChosen: "NO_STOPS_CHOSEN",
  /** The line receiving the students would have more subscribers than seats. */
  NotEnoughSeats: "NOT_ENOUGH_SEATS",
} as const;

export const opsDayQuerySchema = z.object({ date: z.iso.date().optional() });
export type OpsDayQuery = z.input<typeof opsDayQuerySchema>;

// ---------------------------------------------------------------------------------------------
// Overview

export const opsOverviewSchema = sgOverviewSchema.extend({
  /** What waits for the Transportation office now (whatever the day shown). */
  queues: z.object({
    emergencies_open: count,
    /** Buses on the road whose GPS device hasn't reported for over 5 minutes. */
    gps_offline: count,
    /** Line changes and model permits not opened yet. */
    requests_new: count,
    complaints_new: count,
    /** Event requests Abu El Hol hasn't answered. */
    events_waiting: count,
  }),
});
export type OpsOverview = z.infer<typeof opsOverviewSchema>;

// ---------------------------------------------------------------------------------------------
// Live map

export const LiveBusStatus = {
  NotStarted: "not_started",
  OnTheRoad: "on_the_road",
  Arrived: "arrived",
  NoService: "no_service",
} as const;
export type LiveBusStatus = (typeof LiveBusStatus)[keyof typeof LiveBusStatus];
const LIVE_BUS_STATUSES = Object.values(LiveBusStatus) as [LiveBusStatus, ...LiveBusStatus[]];

export const liveBusSchema = z.object({
  line: lineSummarySchema,
  /** Today's morning trip, for changing its bus or driver. null on a day with no buses. */
  trip_id: z.string().nullable(),
  bus: z.object({
    plate: z.string(),
    bus_type: busTypeSchema,
    driver_name: z.string(),
    driver_phone: z.string(),
  }),
  replaced: z.boolean(),
  status: z.enum(LIVE_BUS_STATUSES),
  /** Latest GPS fix while on the road. */
  position: geoPointSchema
    .extend({
      heading: z.number().min(0).max(360).nullable(),
      speed_kmh: z.number().nonnegative(),
      recorded_at: isoDateTime(),
    })
    .nullable(),
  /** The last stop the bus passed. */
  near_stop: z.string().nullable(),
  /** Share of the trip done, 0 to 1. */
  progress: z.number().min(0).max(1),
  leaves_at: clockTimeSchema.nullable(),
  subscribers: count,
  rode: count,
  delay_minutes: z.number().int().positive().nullable(),
  /** An SOS from this trip is still open. */
  sos_open: z.boolean(),
});
export type LiveBus = z.infer<typeof liveBusSchema>;

export const liveBusesSchema = z.object({
  generated_at: isoDateTime(),
  campus_location: geoPointSchema,
  items: z.array(liveBusSchema),
});
export type LiveBuses = z.infer<typeof liveBusesSchema>;

// ---------------------------------------------------------------------------------------------
// Lines

const opsBusSchema = z.object({
  plate: z.string(),
  bus_type: busTypeSchema,
  seats: count,
  driver_name: z.string(),
  driver_phone: z.string(),
});

export const opsLineSchema = z.object({
  line: lineSummarySchema,
  /**
   * The line's first bus and its driver (today's, after any replacement, are on the live map).
   * null for a line that has no bus yet: buses are picked from the bookings.
   */
  bus: opsBusSchema.nullable(),
  stops: count,
  first_pickup: clockTimeSchema.nullable(),
  subscribers: count,
  /** Bookings waiting for payment, holding a seat. */
  reserved: count,
  seats_free: count,
  /** Seats the office opened on the whole line. */
  seats: count.optional(),
  /** How many buses serve the line. */
  buses_count: count.optional(),
});
export type OpsLine = z.infer<typeof opsLineSchema>;

export const opsLinesSchema = z.object({
  items: z.array(opsLineSchema),
  totals: z.object({ lines: count, seats: count, subscribers: count, seats_free: count }),
});
export type OpsLines = z.infer<typeof opsLinesSchema>;

export const opsLineParamsSchema = z.object({ line_id: z.string().min(1) });

export const opsLineDetailSchema = opsLineSchema.extend({
  stops_list: z.array(
    z.object({
      order: z.number().int().positive(),
      name: z.string(),
      pickup_time: clockTimeSchema.nullable(),
      subscribers: count,
      stop_id: z.string().optional(),
      /** Where the stop is on the map; null until the office sets it. */
      location: geoPointSchema.nullable().optional(),
    }),
  ),
  /** The line's subscribers, by stop. */
  students: z.array(
    z.object({
      student_id: z.string(),
      identifier: z.string(),
      name: z.string(),
      stop_order: z.number().int().positive(),
      stop_name: z.string(),
      pickup_time: clockTimeSchema.nullable(),
    }),
  ),
  /** Today's morning trip, for changing its bus or driver. null on a day with no buses. */
  today_trip_id: z.string().nullable(),
});
export type OpsLineDetail = z.infer<typeof opsLineDetailSchema>;

/** A point inside Egypt: anything outside is a typo (swapped or missing digits). */
export const EGYPT_BOUNDS = { lat: [22, 31.8], lng: [24.7, 36.9] } as const;

export const stopLocationParamsSchema = z.object({
  line_id: z.string().min(1),
  stop_id: z.string().min(1),
});
export const stopLocationBodySchema = z.object({
  lat: z.number().min(EGYPT_BOUNDS.lat[0]).max(EGYPT_BOUNDS.lat[1]),
  lng: z.number().min(EGYPT_BOUNDS.lng[0]).max(EGYPT_BOUNDS.lng[1]),
});
export type StopLocationBody = z.infer<typeof stopLocationBodySchema>;
export const stopLocationSchema = z.object({ stop_id: z.string(), location: geoPointSchema });
export type StopLocation = z.infer<typeof stopLocationSchema>;

// ---------------------------------------------------------------------------------------------
// Adding, deleting and merging lines

export const MergeMode = { Full: "full", Partial: "partial" } as const;
export type MergeMode = (typeof MergeMode)[keyof typeof MergeMode];

/** Every bus reaches campus at this time, so every pickup is before it. */
export const CAMPUS_ARRIVAL_TIME = "08:30";
export const MIN_LINE_STOPS = 2;

const lineStopInputSchema = z.object({
  pickup_time: clockTimeSchema,
  name_ar: z.string().trim().min(1),
  name_en: z.string().trim().min(1),
});

const lineDriverInputSchema = z.object({
  name_ar: z.string().trim().min(1),
  name_en: z.string().trim().min(1),
  /** Egyptian mobile, 11 digits. */
  phone: z.string().trim().regex(PHONE_PATTERN),
});

/** A new line: its stops in order, at least two, with times that only go up. */
export const createLineBodySchema = z.object({
  code: z.string().trim().min(1),
  name_ar: z.string().trim().min(1),
  name_en: z.string().trim().min(1),
  /** Seats the office opens on the whole line; buses are picked later, from the bookings. */
  total_seats: z.number().int().positive().max(5000).optional(),
  morning_departure_time: clockTimeSchema.optional(),
  return_departure_time: clockTimeSchema.optional(),
  /** Older form: one bus with its driver at once. */
  bus_type: busTypeSchema.optional(),
  plate: z.string().trim().min(1).optional(),
  driver: lineDriverInputSchema.optional(),
  stops: z.array(lineStopInputSchema).min(MIN_LINE_STOPS),
});
export type CreateLineBody = z.infer<typeof createLineBodySchema>;

export const mergeLinesBodySchema = z.object({
  from_line_id: z.string().min(1),
  into_line_id: z.string().min(1),
  mode: z.enum([MergeMode.Full, MergeMode.Partial]),
  /** The stops of the first line that move: for a partial merge (ignored for a full one). */
  stop_orders: z.array(z.number().int().positive()).optional(),
});
export type MergeLinesBody = z.infer<typeof mergeLinesBodySchema>;

/** What a merge would do, shown before the office confirms it. */
export const mergePreviewSchema = z.object({
  moving_students: count,
  into_seats: count,
  into_subscribers_after: count,
  /** false when the line receiving them would be over its seats. */
  fits: z.boolean(),
  stops_moving: z.array(
    z.object({
      order: z.number().int().positive(),
      name: z.string(),
      pickup_time: clockTimeSchema.nullable(),
      students: count,
    }),
  ),
});
export type MergePreview = z.infer<typeof mergePreviewSchema>;

export const mergeResultSchema = z.object({
  into_line: opsLineDetailSchema,
  /** true after a full merge, or a partial one that moved every stop. */
  from_line_deleted: z.boolean(),
  moved_students: count,
});
export type MergeResult = z.infer<typeof mergeResultSchema>;

// ---------------------------------------------------------------------------------------------
// Attendance

export const attendanceQuerySchema = z.object({
  line_id: z.string().min(1),
  date: z.iso.date().optional(),
});
export type AttendanceQuery = z.input<typeof attendanceQuerySchema>;

export const lineAttendanceSchema = z.object({
  date: z.iso.date(),
  line: lineSummarySchema,
  is_service_day: z.boolean(),
  /** The morning trip: not started, on the road, or ended. null on a day with no buses. */
  trip_status: z.enum(["not_started", "in_progress", "ended"]).nullable(),
  counts: riderCountsSchema,
  riders: z.array(riderSchema),
});
export type LineAttendance = z.infer<typeof lineAttendanceSchema>;

// ---------------------------------------------------------------------------------------------
// Students

const SUBSCRIPTION_STATUSES = Object.values(SubscriptionStatus) as [
  SubscriptionStatus,
  ...SubscriptionStatus[],
];

/** Students and staff share the office's list; staff ride for free and have no guardian. */
export const RIDER_TYPES = ["student", "employee"] as const;
export type RiderType = (typeof RIDER_TYPES)[number];

export const studentsQuerySchema = z.object({
  q: z.string().trim().max(60).optional(),
  line_id: z.string().optional(),
  standing: z.enum(STANDINGS).optional(),
  rider_type: z.enum(RIDER_TYPES).optional(),
  page: z.coerce.number().int().positive().optional(),
});
export type StudentsQuery = z.input<typeof studentsQuerySchema>;

export const opsStudentSchema = z.object({
  student_id: z.string(),
  rider_type: z.enum(RIDER_TYPES),
  identifier: z.string(),
  name: z.string(),
  line: lineSummarySchema.nullable(),
  stop_name: z.string().nullable(),
  subscription_status: z.enum(SUBSCRIPTION_STATUSES).nullable(),
  /** Warnings, suspensions and bans (see discipline). */
  standing: z.enum(STANDINGS),
});
export type OpsStudent = z.infer<typeof opsStudentSchema>;

export const STUDENTS_PAGE_SIZE = 25;

export const opsStudentsSchema = z.object({
  items: z.array(opsStudentSchema),
  total: count,
  page: z.number().int().positive(),
  page_size: z.number().int().positive(),
});
export type OpsStudents = z.infer<typeof opsStudentsSchema>;

export const opsStudentParamsSchema = z.object({ student_id: z.string().min(1) });

const REQUEST_KIND_VALUES = Object.values(RequestKind) as [RequestKind, ...RequestKind[]];

export const opsStudentDetailSchema = opsStudentSchema.extend({
  faculty: z.string().nullable(),
  level: z.number().int().positive().nullable(),
  phone: z.string().nullable(),
  pickup_time: clockTimeSchema.nullable(),
  guardian: z
    .object({ name: z.string(), phone: z.string().nullable(), has_account: z.boolean() })
    .nullable(),
  /** This term's morning trips so far. */
  trips: z.object({ rode: count, not_going: count, absent: count }),
  requests: z.array(
    z.object({
      request_id: z.string(),
      reference: z.string(),
      kind: z.enum(REQUEST_KIND_VALUES),
      status: requestStatusSchema,
      received_at: isoDateTime(),
      /** The viewer's office handles it (Transportation, not Finance), so the link opens its desk. */
      handled_here: z.boolean(),
    }),
  ),
});
export type OpsStudentDetail = z.infer<typeof opsStudentDetailSchema>;

// ---------------------------------------------------------------------------------------------
// Buses and drivers

export const opsFleetSchema = fleetSchema.extend({
  /** Today's morning trip per line, for changing a line's bus or driver. */
  trips: z.array(z.object({ line_id: z.string(), trip_id: z.string() })),
});
export type OpsFleet = z.infer<typeof opsFleetSchema>;
