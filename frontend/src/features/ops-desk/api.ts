import { callEndpoint, type RequestOptions } from "@/lib/api/client";
import { HttpMethod, defineEndpoint } from "@/lib/api/endpoint";
import { Role } from "@/lib/auth/roles";
import {
  attendanceQuerySchema,
  createLineBodySchema,
  deleteLineResultSchema,
  mergeLinesBodySchema,
  mergePreviewSchema,
  mergeResultSchema,
  type CreateLineBody,
  type MergeLinesBody,
  type MergePreview,
  type MergeResult,
  liveBusesSchema,
  lineAttendanceSchema,
  opsDayQuerySchema,
  opsFleetSchema,
  opsLineDetailSchema,
  opsLineParamsSchema,
  opsLinesSchema,
  opsOverviewSchema,
  opsStudentDetailSchema,
  opsStudentParamsSchema,
  opsStudentsSchema,
  studentsQuerySchema,
  type AttendanceQuery,
  type LineAttendance,
  type LiveBuses,
  type OpsDayQuery,
  type OpsFleet,
  type OpsLineDetail,
  type OpsLines,
  type OpsOverview,
  type OpsStudentDetail,
  type OpsStudents,
  type StudentsQuery,
} from "./schema";

const TAG = "operations";
const TRANSPORT = [Role.SuperAdmin, Role.Transport];
/** The students pages: Transportation, and Student Affairs for discipline. */
const STUDENT_DESKS = [Role.Transport, Role.StudentAffairs, Role.SuperAdmin];

export const getOpsOverviewEndpoint = defineEndpoint({
  id: "ops.overview",
  method: HttpMethod.Get,
  path: "/admin/overview",
  summary:
    "The Transportation office's home: the same day view as the Secretary General's " +
    "(riding per line, delays, SOS, event buses) plus `queues`, what waits for the office " +
    "now (`gps_offline`: buses on the road whose device hasn't reported for over 5 min). `date` defaults to today; up to 31 days back. Errors: DATE_INVALID (422).",
  tag: TAG,
  access: TRANSPORT,
  query: opsDayQuerySchema,
  response: opsOverviewSchema,
});

export const getLiveBusesEndpoint = defineEndpoint({
  id: "ops.live",
  method: HttpMethod.Get,
  path: "/admin/live",
  summary:
    "Every line's bus this morning on one map: latest GPS fix, the last stop passed, share " +
    "of the trip done, riders scanned, the crew's delay and any open SOS. After the first " +
    "read, follow `bus.location` on the WebSocket (the app re-reads every 10 s until then). " +
    "GPS: the bus's device sends a fix every 5-10 s; the server pushes `bus.location` " +
    "{ trip_id, lat, lng, heading, speed_kmh, recorded_at } and keeps the last fix when the " +
    "device goes quiet (never drops `position`). The app judges freshness from `recorded_at`: " +
    "under 2 min live, 2-5 min late, over 5 min disconnected (grey pin, warning).",
  tag: TAG,
  access: TRANSPORT,
  response: liveBusesSchema,
});

export const listOpsLinesEndpoint = defineEndpoint({
  id: "ops.lines",
  method: HttpMethod.Get,
  path: "/admin/lines",
  summary:
    "Every line with its own bus and driver, stops, subscribers, held seats and free seats, " +
    "in the university's order.",
  tag: TAG,
  access: TRANSPORT,
  response: opsLinesSchema,
});

export const getOpsLineEndpoint = defineEndpoint({
  id: "ops.line",
  method: HttpMethod.Get,
  path: "/admin/lines/{line_id}",
  summary:
    "One line: its stops with subscribers at each, its subscribers by stop, and today's " +
    "morning trip id (for changing the bus or driver). Errors: LINE_NOT_FOUND (404).",
  tag: TAG,
  access: TRANSPORT,
  params: opsLineParamsSchema,
  response: opsLineDetailSchema,
});

export const getLineAttendanceEndpoint = defineEndpoint({
  id: "ops.attendance",
  method: HttpMethod.Get,
  path: "/admin/attendance",
  summary:
    "Who rode one line's morning trip on one day: every subscriber with boarded, left on the " +
    "way (with the reason), not going (with the reason) or absent. `date` defaults to today; " +
    "up to 31 days back. Errors: DATE_INVALID (422), LINE_NOT_FOUND (404).",
  tag: TAG,
  access: TRANSPORT,
  query: attendanceQuerySchema,
  response: lineAttendanceSchema,
});

export const listOpsStudentsEndpoint = defineEndpoint({
  id: "ops.students",
  method: HttpMethod.Get,
  path: "/admin/students",
  summary:
    "Students and staff with a subscription this term. `q`: university or staff ID, or part " +
    "of the name; `line_id`; `standing` (good, warned, suspended, banned); `rider_type` " +
    "(student, employee). 25 a page, by name. Student Affairs opens it too, to warn, " +
    "suspend or ban students (never staff).",
  tag: TAG,
  access: STUDENT_DESKS,
  query: studentsQuerySchema,
  response: opsStudentsSchema,
});

export const getOpsStudentEndpoint = defineEndpoint({
  id: "ops.student",
  method: HttpMethod.Get,
  path: "/admin/students/{student_id}",
  summary:
    "One student or staff member for the office (`rider_type`): contact, guardian (null for " +
    "staff), seat, this term's morning trips so far and their requests, with their standing. " +
    "Errors: STUDENT_NOT_FOUND (404).",
  tag: TAG,
  access: STUDENT_DESKS,
  params: opsStudentParamsSchema,
  response: opsStudentDetailSchema,
});

export const getOpsFleetEndpoint = defineEndpoint({
  id: "ops.fleet",
  method: HttpMethod.Get,
  path: "/admin/buses",
  summary:
    "Every bus with its driver and what it does today (the same shape as Abu El Hol's " +
    "fleet), plus today's morning trip per line for changing a line's bus or driver.",
  tag: TAG,
  access: TRANSPORT,
  response: opsFleetSchema,
});

/** Adding, deleting and merging lines: the Transportation office only (the super admin watches). */
const LINE_EDITORS = [Role.Transport];

export const createLineEndpoint = defineEndpoint({
  id: "ops.lines.create",
  method: HttpMethod.Post,
  path: "/admin/lines",
  summary:
    "Add a line: number (unique among running lines), name in Arabic and English, bus type, " +
    "plate, driver (names + mobile 01[0125]XXXXXXXX) and 2 to 30 stops in order with rising " +
    "pick-up times (the campus stop is implied). Seats come from the bus type; the line opens " +
    "empty. Logged as line_created. Errors: LINE_CODE_TAKEN (409), STOPS_NOT_IN_ORDER (422).",
  tag: TAG,
  access: LINE_EDITORS,
  idempotent: true,
  body: createLineBodySchema,
  response: opsLineDetailSchema,
});

export const deleteLineEndpoint = defineEndpoint({
  id: "ops.lines.delete",
  method: HttpMethod.Delete,
  path: "/admin/lines/{line_id}",
  summary:
    "Delete a line with no subscribers and no held bookings (merge them into another line " +
    "first). Its past trips stay in the reports. Logged as line_deleted. Errors: " +
    "LINE_NOT_FOUND (404), LINE_HAS_SUBSCRIBERS (409).",
  tag: TAG,
  access: LINE_EDITORS,
  idempotent: true,
  params: opsLineParamsSchema,
  response: deleteLineResultSchema,
});

const MERGE_RULES =
  "`full` moves every stop of `from_line_id` and its subscribers to `into_line_id` (stops " +
  "sorted by pick-up time, each student keeps their stop) and deletes the first line. " +
  "`partial` moves only `stop_orders` with their students; choosing every stop is a full " +
  "merge. Refused when the moving students don't fit the bus of the line merged into.";

export const previewMergeEndpoint = defineEndpoint({
  id: "ops.lines.mergePreview",
  method: HttpMethod.Post,
  path: "/admin/lines/merge/preview",
  summary:
    `What a merge would do, changing nothing. ${MERGE_RULES} Errors: LINE_NOT_FOUND (404), ` +
    "SAME_LINE, NO_STOPS_CHOSEN (422).",
  tag: TAG,
  access: LINE_EDITORS,
  body: mergeLinesBodySchema,
  response: mergePreviewSchema,
});

export const mergeLinesEndpoint = defineEndpoint({
  id: "ops.lines.merge",
  method: HttpMethod.Post,
  path: "/admin/lines/merge",
  summary:
    `Merge two lines. ${MERGE_RULES} Every student moved and their guardians get a ` +
    "line_changed notification (new line, stop and pick-up time). Logged as lines_merged. " +
    "Errors: LINE_NOT_FOUND (404), SAME_LINE, NO_STOPS_CHOSEN, NOT_ENOUGH_SEATS (422).",
  tag: TAG,
  access: LINE_EDITORS,
  idempotent: true,
  body: mergeLinesBodySchema,
  response: mergeResultSchema,
});

export function getOpsOverview(
  query: OpsDayQuery = {},
  options?: RequestOptions,
): Promise<OpsOverview> {
  return callEndpoint(getOpsOverviewEndpoint, { query }, options);
}

export function getLiveBuses(options?: RequestOptions): Promise<LiveBuses> {
  return callEndpoint(getLiveBusesEndpoint, {}, options);
}

export function listOpsLines(options?: RequestOptions): Promise<OpsLines> {
  return callEndpoint(listOpsLinesEndpoint, {}, options);
}

export function getOpsLine(lineId: string, options?: RequestOptions): Promise<OpsLineDetail> {
  return callEndpoint(getOpsLineEndpoint, { params: { line_id: lineId } }, options);
}

export function getLineAttendance(
  query: AttendanceQuery,
  options?: RequestOptions,
): Promise<LineAttendance> {
  return callEndpoint(getLineAttendanceEndpoint, { query }, options);
}

export function listOpsStudents(
  query: StudentsQuery = {},
  options?: RequestOptions,
): Promise<OpsStudents> {
  return callEndpoint(listOpsStudentsEndpoint, { query }, options);
}

export function getOpsStudent(
  studentId: string,
  options?: RequestOptions,
): Promise<OpsStudentDetail> {
  return callEndpoint(getOpsStudentEndpoint, { params: { student_id: studentId } }, options);
}

export function getOpsFleet(options?: RequestOptions): Promise<OpsFleet> {
  return callEndpoint(getOpsFleetEndpoint, {}, options);
}

export function createLine(body: CreateLineBody, options?: RequestOptions): Promise<OpsLineDetail> {
  return callEndpoint(createLineEndpoint, { body }, options);
}

export function deleteLine(lineId: string, options?: RequestOptions): Promise<{ deleted: true }> {
  return callEndpoint(deleteLineEndpoint, { params: { line_id: lineId } }, options);
}

export function previewMerge(
  body: MergeLinesBody,
  options?: RequestOptions,
): Promise<MergePreview> {
  return callEndpoint(previewMergeEndpoint, { body }, options);
}

export function mergeLines(body: MergeLinesBody, options?: RequestOptions): Promise<MergeResult> {
  return callEndpoint(mergeLinesEndpoint, { body }, options);
}

export const opsDeskEndpoints = [
  createLineEndpoint,
  deleteLineEndpoint,
  previewMergeEndpoint,
  mergeLinesEndpoint,
  getOpsOverviewEndpoint,
  getLiveBusesEndpoint,
  listOpsLinesEndpoint,
  getOpsLineEndpoint,
  getLineAttendanceEndpoint,
  listOpsStudentsEndpoint,
  getOpsStudentEndpoint,
  getOpsFleetEndpoint,
];
