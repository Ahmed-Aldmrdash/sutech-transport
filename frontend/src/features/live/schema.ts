import { z } from "zod";

export const liveTicketSchema = z.object({
  /** Opens one WebSocket within a minute: /ws?ticket=... */
  ticket: z.string().min(16),
  expires_in: z.number().int().positive(),
});
export type LiveTicket = z.infer<typeof liveTicketSchema>;

export const pushPublicKeySchema = z.object({
  /** The VAPID public key, base64url, for PushManager.subscribe. */
  public_key: z.string().min(20),
});

export const pushSubscribeBodySchema = z.object({
  endpoint: z.url().startsWith("https://"),
  keys: z.object({ p256dh: z.string().min(10), auth: z.string().min(4) }),
  user_agent: z.string().max(255).optional(),
});
export type PushSubscribeBody = z.infer<typeof pushSubscribeBodySchema>;

export const pushSubscribedSchema = z.object({
  subscribed: z.boolean(),
  /** How many of the person's browsers get notifications. */
  devices: z.number().int().nonnegative(),
});
export const pushRemoveBodySchema = z.object({ endpoint: z.string().min(10) });
export const pushRemovedSchema = z.object({ subscribed: z.literal(false) });
export const pushTestSchema = z.object({ sent: z.boolean() });

export const clientErrorBodySchema = z.object({
  message: z.string().max(500),
  path: z.string().max(300),
  digest: z.string().max(100).optional(),
  stack: z.string().max(4000).optional(),
  user_agent: z.string().max(300).optional(),
});
export type ClientErrorBody = z.infer<typeof clientErrorBodySchema>;
export const clientErrorAcceptedSchema = z.object({ accepted: z.boolean().optional() });

/** What the WebSocket sends when something new is waiting for the person. */
export const liveMessageSchema = z.object({
  event: z.string(),
  data: z.record(z.string(), z.unknown()).optional(),
});
export const LiveEvent = { NotificationNew: "notification.new" } as const;
