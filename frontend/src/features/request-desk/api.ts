import { callEndpoint, type RequestOptions } from "@/lib/api/client";
import { HttpMethod, defineEndpoint } from "@/lib/api/endpoint";
import { Role } from "@/lib/auth/roles";
import {
  deskActionBodySchema,
  deskRequestListQuerySchema,
  deskRequestListSchema,
  deskRequestParamsSchema,
  deskRequestSchema,
  type DeskActionBody,
  type DeskRequest,
  type DeskRequestList,
  type DeskRequestListQuery,
} from "./schema";

const TAG = "request-desk";
/** Each office gets only its own requests; the server filters (see the summaries). */
const DESKS = [Role.SuperAdmin, Role.Transport, Role.Finance];

export const listDeskRequestsEndpoint = defineEndpoint({
  id: "requestDesk.list",
  method: HttpMethod.Get,
  path: "/admin/requests",
  summary:
    "The caller's office queue. Transportation: line changes (after the guardian approved), " +
    "model permits and complaints except payment ones. Finance: refunds (after the guardian " +
    "approved) and payment complaints. Requests waiting for the guardian, or refused by the " +
    "guardian, never reach an office (the guardian's word is final); a student whose guardian " +
    "has no account goes straight to the office, which calls the guardian. Super admin: everything. Filter by `kind` (repeatable), `stage` " +
    "(new / in_review / closed) and search `q` (university ID, name or request number). " +
    "`counts` holds the totals per stage for the tabs.",
  tag: TAG,
  access: DESKS,
  query: deskRequestListQuerySchema,
  response: deskRequestListSchema,
});

export const getDeskRequestEndpoint = defineEndpoint({
  id: "requestDesk.get",
  method: HttpMethod.Get,
  path: "/admin/requests/{request_id}",
  summary:
    "One request with the student, what the caller may do now (`allowed_actions`), ready " +
    "answers to start from and, for a line change, the free seats on the new line. " +
    "Errors: NOT_FOUND (404, also for another office's request, or one still waiting for " +
    "or refused by the guardian).",
  tag: TAG,
  access: DESKS,
  params: deskRequestParamsSchema,
  response: deskRequestSchema,
});

export const actOnDeskRequestEndpoint = defineEndpoint({
  id: "requestDesk.act",
  method: HttpMethod.Patch,
  path: "/admin/requests/{request_id}",
  summary:
    "open (take it; optional note), approve / reject (line change, refund, model permit), " +
    "resolve (complaint; `action_taken: true` tells the guardian what was done, without the " +
    "student's words) or forward (complaint, Transportation office only, once opened: " +
    "`forward_to` registration / hse / guardian with a `note` of 5+ letters, once per target; " +
    "the guardian gets only a notification with the category and the note). A complaint is " +
    "never a violation and never reaches the guardian otherwise. Reject and resolve need a `note`; approving an exceptional refund " +
    "needs `refund_piasters`. Approving moves the student's line from the change's start date, " +
    "or cancels the subscription for a refund. The student gets a notification; logged in the " +
    "audit log. Acting on a request waiting for or refused by the guardian returns 404, " +
    "like any request the office can't see. Errors: REQUEST_CLOSED, SEAT_UNAVAILABLE (409), NOTE_REQUIRED, " +
    "ACTION_NOT_ALLOWED, REFUND_AMOUNT_INVALID, FORWARD_TARGET_REQUIRED (422), ALREADY_FORWARDED (409), NOT_FOUND (404).",
  tag: TAG,
  access: DESKS,
  idempotent: true,
  params: deskRequestParamsSchema,
  body: deskActionBodySchema,
  response: deskRequestSchema,
});

export function listDeskRequests(
  query: DeskRequestListQuery = {},
  options?: RequestOptions,
): Promise<DeskRequestList> {
  return callEndpoint(listDeskRequestsEndpoint, { query }, options);
}

export function getDeskRequest(requestId: string, options?: RequestOptions): Promise<DeskRequest> {
  return callEndpoint(getDeskRequestEndpoint, { params: { request_id: requestId } }, options);
}

export function actOnDeskRequest(
  requestId: string,
  body: DeskActionBody,
  options?: RequestOptions,
): Promise<DeskRequest> {
  return callEndpoint(
    actOnDeskRequestEndpoint,
    { params: { request_id: requestId }, body },
    options,
  );
}

export const requestDeskEndpoints = [
  listDeskRequestsEndpoint,
  getDeskRequestEndpoint,
  actOnDeskRequestEndpoint,
];
