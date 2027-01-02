import { callEndpoint, type RequestOptions } from "@/lib/api/client";
import { HttpMethod, defineEndpoint } from "@/lib/api/endpoint";
import { Role } from "@/lib/auth/roles";
import {
  attendanceQuerySchema,
  createLineBodySchema,
  liveBusesSchema,
  lineAttendanceSchema,
  mergeLinesBodySchema,
  mergePreviewSchema,
  mergeResultSchema,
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
  type CreateLineBody,
  type LineAttendance,
  type LiveBuses,
  type MergeLinesBody,
  type MergePreview,
  type MergeResult,
  type OpsDayQuery,
  type OpsFleet,
  type OpsLineDetail,
  type OpsLines,
  type OpsOverview,
  type OpsStudentDetail,
  type OpsStudents,
  type StudentsQuery,
  stopLocationBodySchema,
  stopLocationParamsSchema,
  stopLocationSchema,
  type StopLocation,
  type StopLocationBody,
} from "./schema";

const TAG = "operations";
const TRANSPORT = [Role.SuperAdmin, Role.Transport];
/** Adding, deleting and merging lines: the Transportation office only (the super admin views). */
const TRANSPORT_ONLY = [Role.Transport];
/** The students pages: Transportation, and Student Affairs for discipline. */
const STUDENT_DESKS = [Role.Transport, Role.StudentAffairs, Role.SuperAdmin];

export const getOpsOverviewEndpoint = defineEndpoint({
  id: "ops.overview",
  method: HttpMethod.Get,
  path: "/admin/overview",
  summary:
    "The Transportation office's home: the same day view as the Secretary General's " +
    "(riding per line, delays, SOS, event buses) plus `queues`, what waits for the office " +
    "now. `date` defaults to today; up to 31 days back. Errors: DATE_INVALID (422).",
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
    "of the trip done, riders scanned, the crew's delay and any open SOS. The GPS device " +
    "in the bus sends a fix every 5-10 seconds. After the first read, follow `bus.location` " +
    "on the WebSocket { trip_id, lat, lng, heading, speed_kmh, recorded_at } (the app " +
    "re-reads every 10 s until then). The app works out live (under 2 min), stale (2 to 5 " +
    "min) or offline (over 5 min) from `recorded_at`.",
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

export const createLineEndpoint = defineEndpoint({
  id: "ops.createLine",
  method: HttpMethod.Post,
  path: "/admin/lines",
  summary:
    "Adds a line: a unique `code`, its name in Arabic and English, the bus type and plate, " +
    "the driver (names in both languages and a phone) and its stops in order, at least two, " +
    "each with a pickup time and a name in both languages. The times only go up from one stop " +
    "to the next and are before the 08:30 campus arrival. The new line appears at once on every student's lines list. Only the " +
    "Transportation office can add a line; the super admin can only view. Errors: " +
    "LINE_CODE_TAKEN (409), STOPS_NOT_IN_ORDER (422), FORBIDDEN (403).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  idempotent: true,
  body: createLineBodySchema,
  response: opsLineDetailSchema,
});

export const deleteLineEndpoint = defineEndpoint({
  id: "ops.deleteLine",
  method: HttpMethod.Delete,
  path: "/admin/lines/{line_id}",
  summary:
    "Deletes a line. Refused while the line has subscribers (reserved, in payment review " +
    "or active): the office merges them into another line first. The app asks the office " +
    "to type the line's code before it sends this. Answers the lines list after the " +
    "delete. Only the Transportation office; the super admin can only view. Errors: " +
    "LINE_NOT_FOUND (404), LINE_HAS_SUBSCRIBERS (409), FORBIDDEN (403).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  idempotent: true,
  params: opsLineParamsSchema,
  response: opsLinesSchema,
});

export const previewMergeLinesEndpoint = defineEndpoint({
  id: "ops.previewMerge",
  method: HttpMethod.Post,
  path: "/admin/lines/merge/preview",
  summary:
    "What a merge of two lines would do, without doing it: how many students move, the " +
    "seats of the line receiving them, its subscribers after the merge and whether they " +
    "fit (`fits`). `mode` is `full` (every stop and every subscriber of `from_line_id` " +
    "moves) or `partial` (only the stops in `stop_orders`, with their students; choosing " +
    "every stop is a full merge). Subscribers are everyone holding a seat: reserved, in " +
    "payment review or active. Errors: LINE_NOT_FOUND (404), SAME_LINE (422), " +
    "NO_STOPS_CHOSEN (422), FORBIDDEN (403).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  body: mergeLinesBodySchema,
  response: mergePreviewSchema,
});

export const mergeLinesEndpoint = defineEndpoint({
  id: "ops.mergeLines",
  method: HttpMethod.Post,
  path: "/admin/lines/merge",
  summary:
    "Merges `from_line_id` into `into_line_id`. Full: all its stops join the other line, " +
    "ordered by pickup time, all its subscribers move to the other line on the same " +
    "stops, and the line is deleted. Partial: only the chosen stops and their students " +
    "move and the line keeps its other stops (choosing every stop is a full merge). Every " +
    "student who moved, and their guardian, gets a `line_changed` notification with the " +
    "new line, stop and time. Refused when the line receiving them would have more " +
    "subscribers than seats. A line change request for a stop that moved follows it. " +
    "Logged in the audit log. Only the Transportation office; " +
    "the super admin can only view. Errors: LINE_NOT_FOUND (404), SAME_LINE (422), " +
    "NO_STOPS_CHOSEN (422), NOT_ENOUGH_SEATS (409), FORBIDDEN (403).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  idempotent: true,
  body: mergeLinesBodySchema,
  response: mergeResultSchema,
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

export function setStopLocation(
  lineId: string,
  stopId: string,
  body: StopLocationBody,
  options?: RequestOptions,
): Promise<StopLocation> {
  return callEndpoint(
    setStopLocationEndpoint,
    { params: { line_id: lineId, stop_id: stopId }, body },
    options,
  );
}

export function getOpsLine(lineId: string, options?: RequestOptions): Promise<OpsLineDetail> {
  return callEndpoint(getOpsLineEndpoint, { params: { line_id: lineId } }, options);
}

export function createLine(body: CreateLineBody, options?: RequestOptions): Promise<OpsLineDetail> {
  return callEndpoint(createLineEndpoint, { body }, options);
}

export function deleteLine(lineId: string, options?: RequestOptions): Promise<OpsLines> {
  return callEndpoint(deleteLineEndpoint, { params: { line_id: lineId } }, options);
}

export function previewMergeLines(
  body: MergeLinesBody,
  options?: RequestOptions,
): Promise<MergePreview> {
  return callEndpoint(previewMergeLinesEndpoint, { body }, options);
}

export function mergeLines(body: MergeLinesBody, options?: RequestOptions): Promise<MergeResult> {
  return callEndpoint(mergeLinesEndpoint, { body }, options);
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

export const setStopLocationEndpoint = defineEndpoint({
  id: "ops.setStopLocation",
  method: HttpMethod.Put,
  path: "/admin/lines/{line_id}/stops/{stop_id}/location",
  summary:
    "Pins a stop on the map (the Transportation office). The point must be inside Egypt " +
    "(lat 22 to 31.8, lng 24.7 to 36.9), so a swapped or mistyped pair is refused (422). " +
    "Students then see the stop on their map. Written to the audit log. Errors: " +
    "LINE_NOT_FOUND, STOP_NOT_FOUND (404).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  params: stopLocationParamsSchema,
  body: stopLocationBodySchema,
  response: stopLocationSchema,
});

export const opsDeskEndpoints = [
  setStopLocationEndpoint,
  getOpsOverviewEndpoint,
  getLiveBusesEndpoint,
  listOpsLinesEndpoint,
  getOpsLineEndpoint,
  createLineEndpoint,
  deleteLineEndpoint,
  previewMergeLinesEndpoint,
  mergeLinesEndpoint,
  getLineAttendanceEndpoint,
  listOpsStudentsEndpoint,
  getOpsStudentEndpoint,
  getOpsFleetEndpoint,
];
