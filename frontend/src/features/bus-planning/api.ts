import { callEndpoint, type RequestOptions } from "@/lib/api/client";
import { HttpMethod, defineEndpoint } from "@/lib/api/endpoint";
import { Role } from "@/lib/auth/roles";
import {
  addLineBusBodySchema,
  assignmentParamsSchema,
  busPlanBodySchema,
  fleetReplyBodySchema,
  fleetRequestBodySchema,
  fleetRequestParamsSchema,
  fleetRequestSchema,
  fleetRequestsSchema,
  fleetReviewBodySchema,
  fleetUnitBodySchema,
  fleetUnitParamsSchema,
  lineBusesSchema,
  lineParamsSchema,
  lineSettingsBodySchema,
  lineSettingsSchema,
  planningLineSchema,
  planningSchema,
  studentBusBodySchema,
  subscriptionParamsSchema,
  supervisorBodySchema,
  supervisorsSchema,
  startTermBodySchema,
  startedTermSchema,
  termSettingsBodySchema,
  termSettingsSchema,
  termsSchema,
  type StartTermBody,
  type StartedTerm,
  type Terms,
  updateAssignmentBodySchema,
  type AddLineBusBody,
  type BusPlanBody,
  type FleetReplyBody,
  type FleetRequest,
  type FleetRequestBody,
  type FleetRequests,
  type FleetReviewBody,
  type FleetUnitBody,
  type LineBuses,
  type LineSettings,
  type LineSettingsBody,
  type Planning,
  type PlanningLine,
  type StudentBusBody,
  type SupervisorBody,
  type Supervisors,
  type TermSettings,
  type TermSettingsBody,
  type UpdateAssignmentBody,
} from "./schema";

const TAG = "bus-planning";
/** The Transportation office reads and acts; the super admin only looks. */
const OFFICE = [Role.Transport, Role.SuperAdmin];
const TRANSPORT_ONLY = [Role.Transport];
const FLEET_VIEW = [Role.Transport, Role.SuperAdmin, Role.BusCompany];
const FLEET_SIDES = [Role.Transport, Role.BusCompany];

export const getTermSettingsEndpoint = defineEndpoint({
  id: "planning.termSettings",
  method: HttpMethod.Get,
  path: "/admin/term-settings",
  summary:
    "The current term's fee (one price for every line) and the day students first see their " +
    "bus, driver and plate (`bus_details_from`; null shows them at once).",
  tag: TAG,
  access: OFFICE,
  response: termSettingsSchema,
});

export const updateTermSettingsEndpoint = defineEndpoint({
  id: "planning.updateTermSettings",
  method: HttpMethod.Put,
  path: "/admin/term-settings",
  summary:
    "Sets the term's fee (every active line takes it; bookings already made keep their price) " +
    "and/or the bus details day. Transportation office only.",
  tag: TAG,
  access: TRANSPORT_ONLY,
  body: termSettingsBodySchema,
  response: termSettingsSchema,
});

export const updateLineSettingsEndpoint = defineEndpoint({
  id: "planning.updateLine",
  method: HttpMethod.Patch,
  path: "/admin/lines/{line_id}",
  summary:
    "Changes a line's seats (never below the seats already booked: SEATS_BELOW_BOOKED (422) " +
    "with `booked`), its morning and return departure, and stop times.",
  tag: TAG,
  access: TRANSPORT_ONLY,
  params: lineParamsSchema,
  body: lineSettingsBodySchema,
  response: lineSettingsSchema,
});

export const getLineBusesEndpoint = defineEndpoint({
  id: "planning.lineBuses",
  method: HttpMethod.Get,
  path: "/admin/lines/{line_id}/buses",
  summary:
    "A line's buses: the stops each serves, driver, supervisors and riders, and every booked " +
    "student with their bus. Students fill buses in booking order; a shared stop fills the " +
    "first bus, then the next. Only the office sees this split.",
  tag: TAG,
  access: OFFICE,
  params: lineParamsSchema,
  response: lineBusesSchema,
});

export const addLineBusEndpoint = defineEndpoint({
  id: "planning.addLineBus",
  method: HttpMethod.Post,
  path: "/admin/lines/{line_id}/buses",
  summary:
    "Puts a bus on a line with its driver (default: the bus's own), up to four supervisors and " +
    "its stops (none: every stop). Errors: BUS_ON_ANOTHER_LINE (409), " +
    "SUPERVISOR_ON_ANOTHER_BUS (409), NOT_A_SUPERVISOR (422), STOP_NOT_ON_LINE (422).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  params: lineParamsSchema,
  body: addLineBusBodySchema,
  response: lineBusesSchema,
});

export const updateAssignmentEndpoint = defineEndpoint({
  id: "planning.updateAssignment",
  method: HttpMethod.Patch,
  path: "/admin/assignments/{assignment_id}",
  summary:
    "Moves a bus to another line (`line_id`), swaps the bus (`bus_id`) or the driver " +
    "(`driver_id`, null: none), or changes supervisors or stops. A driver taken from another " +
    "bus leaves it, and his account follows him. Students whose bus or driver changed are told.",
  tag: TAG,
  access: TRANSPORT_ONLY,
  params: assignmentParamsSchema,
  body: updateAssignmentBodySchema,
  response: lineBusesSchema,
});

export const removeAssignmentEndpoint = defineEndpoint({
  id: "planning.removeAssignment",
  method: HttpMethod.Delete,
  path: "/admin/assignments/{assignment_id}",
  summary: "Takes a bus off its line; its students go to the line's other buses.",
  tag: TAG,
  access: TRANSPORT_ONLY,
  params: assignmentParamsSchema,
  response: lineBusesSchema,
});

export const setStudentBusEndpoint = defineEndpoint({
  id: "planning.setStudentBus",
  method: HttpMethod.Put,
  path: "/admin/subscriptions/{subscription_id}/bus",
  summary: "Puts one booked student on a bus of their line by hand (null: back to automatic).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  params: subscriptionParamsSchema,
  body: studentBusBodySchema,
  response: lineBusesSchema,
});

export const getPlanningEndpoint = defineEndpoint({
  id: "planning.get",
  method: HttpMethod.Get,
  path: "/admin/planning",
  summary:
    "Every line's bookings (per stop), the bus mix with the fewest empty seats, the office's " +
    "own mix with its leftover seats, and the totals per bus type for the Abu El Hol request.",
  tag: TAG,
  access: OFFICE,
  response: planningSchema,
});

export const setBusPlanEndpoint = defineEndpoint({
  id: "planning.setBusPlan",
  method: HttpMethod.Put,
  path: "/admin/lines/{line_id}/bus-plan",
  summary: "The office's own bus mix for a line (null: use the suggestion).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  params: lineParamsSchema,
  body: busPlanBodySchema,
  response: planningLineSchema,
});

export const listSupervisorsEndpoint = defineEndpoint({
  id: "planning.supervisors",
  method: HttpMethod.Get,
  path: "/admin/supervisors",
  summary: "Every supervisor account and the bus they ride (one bus a day each).",
  tag: TAG,
  access: OFFICE,
  response: supervisorsSchema,
});

export const createSupervisorEndpoint = defineEndpoint({
  id: "planning.createSupervisor",
  method: HttpMethod.Post,
  path: "/admin/supervisors",
  summary: "Adds a supervisor account (SUP-xxxx). Errors: PHONE_TAKEN (409).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  body: supervisorBodySchema,
  response: supervisorsSchema,
});

export const listFleetRequestsEndpoint = defineEndpoint({
  id: "fleet.list",
  method: HttpMethod.Get,
  path: "/fleet-requests",
  summary: "The term's bus requests to Abu El Hol, newest first, with whose turn it is.",
  tag: TAG,
  access: FLEET_VIEW,
  response: fleetRequestsSchema,
});

export const createFleetRequestEndpoint = defineEndpoint({
  id: "fleet.create",
  method: HttpMethod.Post,
  path: "/fleet-requests",
  summary: "The office asks Abu El Hol for buses: a number per bus type, no lines.",
  tag: TAG,
  access: TRANSPORT_ONLY,
  body: fleetRequestBodySchema,
  response: fleetRequestSchema,
});

export const getFleetRequestEndpoint = defineEndpoint({
  id: "fleet.get",
  method: HttpMethod.Get,
  path: "/fleet-requests/{request_id}",
  summary: "One request: the numbers on the table, every step, and the buses sent for it.",
  tag: TAG,
  access: FLEET_VIEW,
  params: fleetRequestParamsSchema,
  response: fleetRequestSchema,
});

export const replyFleetRequestEndpoint = defineEndpoint({
  id: "fleet.reply",
  method: HttpMethod.Post,
  path: "/fleet-requests/{request_id}/reply",
  summary:
    "Accept the numbers on the table, or answer with other numbers (`counter`); the office " +
    "may also change its own request before Abu El Hol answers. Only the office cancels. " +
    "Errors: NOT_YOUR_TURN (409), FLEET_REQUEST_CLOSED (409).",
  tag: TAG,
  access: FLEET_SIDES,
  params: fleetRequestParamsSchema,
  body: fleetReplyBodySchema,
  response: fleetRequestSchema,
});

export const submitFleetUnitEndpoint = defineEndpoint({
  id: "fleet.submitUnit",
  method: HttpMethod.Post,
  path: "/fleet-requests/{request_id}/units",
  summary:
    "Abu El Hol sends one agreed bus with its driver and their papers (no line). Errors: " +
    "FLEET_REQUEST_NOT_AGREED (409), ENOUGH_BUSES_OF_TYPE (409), PLATE_TAKEN (409).",
  tag: TAG,
  access: [Role.BusCompany],
  params: fleetRequestParamsSchema,
  body: fleetUnitBodySchema,
  response: fleetRequestSchema,
});

export const reviewFleetUnitEndpoint = defineEndpoint({
  id: "fleet.reviewUnit",
  method: HttpMethod.Post,
  path: "/fleet-units/{unit_id}/review",
  summary:
    "The office approves a bus with its driver (they join the fleet, the driver gets an " +
    "account) or rejects it with a reason; Abu El Hol sends a replacement on the same request.",
  tag: TAG,
  access: TRANSPORT_ONLY,
  params: fleetUnitParamsSchema,
  body: fleetReviewBodySchema,
  response: fleetRequestSchema,
});

export function listTerms(options?: RequestOptions): Promise<Terms> {
  return callEndpoint(listTermsEndpoint, {}, options);
}
export function startTerm(body: StartTermBody): Promise<StartedTerm> {
  return callEndpoint(startTermEndpoint, { body });
}
export function getTermSettings(options?: RequestOptions): Promise<TermSettings> {
  return callEndpoint(getTermSettingsEndpoint, {}, options);
}
export function updateTermSettings(
  body: TermSettingsBody,
  options?: RequestOptions,
): Promise<TermSettings> {
  return callEndpoint(updateTermSettingsEndpoint, { body }, options);
}
export function updateLineSettings(
  lineId: string,
  body: LineSettingsBody,
  options?: RequestOptions,
): Promise<LineSettings> {
  return callEndpoint(updateLineSettingsEndpoint, { params: { line_id: lineId }, body }, options);
}
export function getLineBuses(lineId: string, options?: RequestOptions): Promise<LineBuses> {
  return callEndpoint(getLineBusesEndpoint, { params: { line_id: lineId } }, options);
}
export function addLineBus(
  lineId: string,
  body: AddLineBusBody,
  options?: RequestOptions,
): Promise<LineBuses> {
  return callEndpoint(addLineBusEndpoint, { params: { line_id: lineId }, body }, options);
}
export function updateAssignment(
  assignmentId: string,
  body: UpdateAssignmentBody,
  options?: RequestOptions,
): Promise<LineBuses> {
  return callEndpoint(
    updateAssignmentEndpoint,
    { params: { assignment_id: assignmentId }, body },
    options,
  );
}
export function removeAssignment(
  assignmentId: string,
  options?: RequestOptions,
): Promise<LineBuses> {
  return callEndpoint(
    removeAssignmentEndpoint,
    { params: { assignment_id: assignmentId } },
    options,
  );
}
export function setStudentBus(
  subscriptionId: string,
  body: StudentBusBody,
  options?: RequestOptions,
): Promise<LineBuses> {
  return callEndpoint(
    setStudentBusEndpoint,
    { params: { subscription_id: subscriptionId }, body },
    options,
  );
}
export function getPlanning(options?: RequestOptions): Promise<Planning> {
  return callEndpoint(getPlanningEndpoint, {}, options);
}
export function setBusPlan(
  lineId: string,
  body: BusPlanBody,
  options?: RequestOptions,
): Promise<PlanningLine> {
  return callEndpoint(setBusPlanEndpoint, { params: { line_id: lineId }, body }, options);
}
export function listSupervisors(options?: RequestOptions): Promise<Supervisors> {
  return callEndpoint(listSupervisorsEndpoint, {}, options);
}
export function createSupervisor(
  body: SupervisorBody,
  options?: RequestOptions,
): Promise<Supervisors> {
  return callEndpoint(createSupervisorEndpoint, { body }, options);
}
export function listFleetRequests(options?: RequestOptions): Promise<FleetRequests> {
  return callEndpoint(listFleetRequestsEndpoint, {}, options);
}
export function createFleetRequest(
  body: FleetRequestBody,
  options?: RequestOptions,
): Promise<FleetRequest> {
  return callEndpoint(createFleetRequestEndpoint, { body }, options);
}
export function getFleetRequest(
  requestId: string,
  options?: RequestOptions,
): Promise<FleetRequest> {
  return callEndpoint(getFleetRequestEndpoint, { params: { request_id: requestId } }, options);
}
export function replyFleetRequest(
  requestId: string,
  body: FleetReplyBody,
  options?: RequestOptions,
): Promise<FleetRequest> {
  return callEndpoint(
    replyFleetRequestEndpoint,
    { params: { request_id: requestId }, body },
    options,
  );
}
export function submitFleetUnit(
  requestId: string,
  body: FleetUnitBody,
  options?: RequestOptions,
): Promise<FleetRequest> {
  return callEndpoint(
    submitFleetUnitEndpoint,
    { params: { request_id: requestId }, body },
    options,
  );
}
export function reviewFleetUnit(
  unitId: string,
  body: FleetReviewBody,
  options?: RequestOptions,
): Promise<FleetRequest> {
  return callEndpoint(reviewFleetUnitEndpoint, { params: { unit_id: unitId }, body }, options);
}

export const listTermsEndpoint = defineEndpoint({
  id: "planning.terms",
  method: HttpMethod.Get,
  path: "/admin/terms",
  summary:
    "Every term, newest first: dates, whether it is the current one, its fee, how many " +
    "bookings it had and how many are still active, and its booking window. `label` is the " +
    "name in the page language.",
  tag: TAG,
  access: OFFICE,
  response: termsSchema,
});

export const startTermEndpoint = defineEndpoint({
  id: "planning.startTerm",
  method: HttpMethod.Post,
  path: "/admin/terms",
  summary:
    "Starts the next term (the Transportation office): it must start after the current one. " +
    "The current term's live bookings end (expired) and its booking window closes; the new " +
    "term becomes the current one and its fee (or the old fee) applies to every active line. " +
    "Students who rode last term get a notification that they can renew on the same line and " +
    "stop, and so do their guardians. Students then renew from their booking page once the " +
    "new booking window opens. Errors: TERM_DATES_INVALID (422), TERM_EXISTS (409).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  body: startTermBodySchema,
  response: startedTermSchema,
});

export const busPlanningEndpoints = [
  listTermsEndpoint,
  startTermEndpoint,
  getTermSettingsEndpoint,
  updateTermSettingsEndpoint,
  updateLineSettingsEndpoint,
  getLineBusesEndpoint,
  addLineBusEndpoint,
  updateAssignmentEndpoint,
  removeAssignmentEndpoint,
  setStudentBusEndpoint,
  getPlanningEndpoint,
  setBusPlanEndpoint,
  listSupervisorsEndpoint,
  createSupervisorEndpoint,
  listFleetRequestsEndpoint,
  createFleetRequestEndpoint,
  getFleetRequestEndpoint,
  replyFleetRequestEndpoint,
  submitFleetUnitEndpoint,
  reviewFleetUnitEndpoint,
];
