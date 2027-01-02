import { callEndpoint } from "@/lib/api/client";
import { HttpMethod, defineEndpoint } from "@/lib/api/endpoint";
import { ALL_ROLES } from "@/lib/auth/roles";
import {
  clientErrorAcceptedSchema,
  clientErrorBodySchema,
  liveTicketSchema,
  pushPublicKeySchema,
  pushRemoveBodySchema,
  pushRemovedSchema,
  pushSubscribeBodySchema,
  pushSubscribedSchema,
  pushTestSchema,
  type ClientErrorBody,
  type LiveTicket,
  type PushSubscribeBody,
} from "./schema";

const TAG = "live";

export const liveTicketEndpoint = defineEndpoint({
  id: "live.ticket",
  method: HttpMethod.Post,
  path: "/live/ticket",
  summary:
    "A one-time ticket (valid 60 seconds, used once) to open the WebSocket " +
    "`wss://<api host>/api/v1/ws?ticket=...` straight to the API host, since the site's proxy " +
    'can\'t carry a WebSocket. The socket then sends {"event": "notification.new", "data": ' +
    "{kind, title, body, target, target_id}} the moment a notification is made for the person.",
  tag: TAG,
  access: ALL_ROLES,
  response: liveTicketSchema,
});

export const pushPublicKeyEndpoint = defineEndpoint({
  id: "push.publicKey",
  method: HttpMethod.Get,
  path: "/push/public-key",
  summary: "The server's VAPID public key for Web Push (made once by the server and kept).",
  tag: TAG,
  access: ALL_ROLES,
  response: pushPublicKeySchema,
});

export const pushSubscribeEndpoint = defineEndpoint({
  id: "push.subscribe",
  method: HttpMethod.Post,
  path: "/push/subscriptions",
  summary:
    "Saves this browser's push subscription: every notification for the person then also " +
    "arrives as a phone notification, even with the app closed. A browser that signed in as " +
    "someone else before now belongs to this person.",
  tag: TAG,
  access: ALL_ROLES,
  body: pushSubscribeBodySchema,
  response: pushSubscribedSchema,
});

export const pushUnsubscribeEndpoint = defineEndpoint({
  id: "push.unsubscribe",
  method: HttpMethod.Post,
  path: "/push/subscriptions/remove",
  summary: "Stops phone notifications on this browser.",
  tag: TAG,
  access: ALL_ROLES,
  body: pushRemoveBodySchema,
  response: pushRemovedSchema,
});

export const pushTestEndpoint = defineEndpoint({
  id: "push.test",
  method: HttpMethod.Post,
  path: "/push/test",
  summary: 'Sends the person a "notifications work" notification, to try it from the settings.',
  tag: TAG,
  access: ALL_ROLES,
  response: pushTestSchema,
});

export const clientErrorEndpoint = defineEndpoint({
  id: "system.clientError",
  method: HttpMethod.Post,
  path: "/client-errors",
  summary:
    "A page that crashed reports it here (message, page, digest, stack), so the team sees it " +
    "in the server log and in Sentry when SENTRY_DSN is set. No personal data. At most 200 a " +
    "minute are kept.",
  tag: TAG,
  access: "public",
  body: clientErrorBodySchema,
  response: clientErrorAcceptedSchema,
});

export const liveEndpoints = [
  liveTicketEndpoint,
  pushPublicKeyEndpoint,
  pushSubscribeEndpoint,
  pushUnsubscribeEndpoint,
  pushTestEndpoint,
  clientErrorEndpoint,
] as const;

export function getLiveTicket(): Promise<LiveTicket> {
  return callEndpoint(liveTicketEndpoint, {});
}
export async function getPushPublicKey(): Promise<string> {
  return (await callEndpoint(pushPublicKeyEndpoint, {})).public_key;
}
export function savePushSubscription(body: PushSubscribeBody) {
  return callEndpoint(pushSubscribeEndpoint, { body });
}
export function removePushSubscription(endpoint: string) {
  return callEndpoint(pushUnsubscribeEndpoint, { body: { endpoint } });
}
export function sendTestPush() {
  return callEndpoint(pushTestEndpoint, {});
}
export function reportClientError(body: ClientErrorBody) {
  return callEndpoint(clientErrorEndpoint, { body });
}
