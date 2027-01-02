import { requireMockAccount } from "@/features/auth/mock-token";
import { registerMock } from "@/lib/api/mock/mock-server";
import {
  clientErrorEndpoint,
  liveTicketEndpoint,
  pushPublicKeyEndpoint,
  pushSubscribeEndpoint,
  pushTestEndpoint,
  pushUnsubscribeEndpoint,
} from "./api";

/** Mock mode has no WebSocket or push server: these answer so the settings page works. */
const endpoints = new Set<string>();

registerMock(liveTicketEndpoint, (_input, { token }) => {
  requireMockAccount(token);
  return { ticket: crypto.randomUUID().replace(/-/g, ""), expires_in: 60 };
});

registerMock(pushPublicKeyEndpoint, (_input, { token }) => {
  requireMockAccount(token);
  // A valid P-256 point, so the browser accepts it; nothing is ever sent with it.
  return {
    public_key:
      "BEl62iUYgUivxIkv69yViEuiBIa-Ib9-SkvMeAtA3LFgDzkrxZJjSgSnfckjBJuBkr3qBUYIHBQFLXYp5Nksh8U",
  };
});

registerMock(pushSubscribeEndpoint, ({ body }, { token }) => {
  requireMockAccount(token);
  endpoints.add(body.endpoint);
  return { subscribed: true, devices: endpoints.size };
});

registerMock(pushUnsubscribeEndpoint, ({ body }, { token }) => {
  requireMockAccount(token);
  endpoints.delete(body.endpoint);
  return { subscribed: false as const };
});

registerMock(pushTestEndpoint, (_input, { token }) => {
  requireMockAccount(token);
  return { sent: true };
});

registerMock(clientErrorEndpoint, () => ({ accepted: true }));
