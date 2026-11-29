import { z } from "zod";
import { isoDateTime } from "@/lib/api/iso-datetime";
import { FORWARD_TARGETS, studentRequestSchema } from "@/features/requests/schema";

/**
 * A complaint the Transportation office forwarded to HSE or Registration (meeting 2026-11-22).
 * Those offices see the whole complaint (they need it to act), the office's note, and reply
 * once; the reply goes back to the Transportation office. Each sees only what was forwarded to
 * it; the super admin sees both, read only.
 */

export const ForwardedErrorCode = {
  /** The office already replied to this forward. */
  AlreadyReplied: "ALREADY_REPLIED",
} as const;

export const FORWARD_REPLY_MIN_LENGTH = 5;
export const FORWARD_REPLY_MAX_LENGTH = 1000;

export const forwardedComplaintSchema = z.object({
  forward_id: z.string(),
  /** Registration or HSE (a forward to the guardian is a notification, not listed here). */
  to: z.enum(FORWARD_TARGETS),
  /** The complaint as the student sent it, with its history. */
  request: studentRequestSchema,
  student: z.object({
    name: z.string(),
    identifier: z.string(),
    phone: z.string(),
    faculty: z.string().nullable(),
    level: z.number().int().nullable(),
  }),
  /** What the Transportation office asks of this office. */
  office_note: z.string(),
  forwarded_by: z.string(),
  forwarded_at: isoDateTime(),
  reply: z.object({ note: z.string(), by_name: z.string(), at: isoDateTime() }).nullable(),
});
export type ForwardedComplaint = z.infer<typeof forwardedComplaintSchema>;

export const forwardedComplaintListSchema = z.object({
  /** Waiting for a reply first (oldest first), then the replied ones (newest first). */
  items: z.array(forwardedComplaintSchema),
});
export type ForwardedComplaintList = z.infer<typeof forwardedComplaintListSchema>;

export const forwardParamsSchema = z.object({ forward_id: z.string().min(1) });

export const forwardReplyBodySchema = z.object({
  note: z.string().trim().min(FORWARD_REPLY_MIN_LENGTH).max(FORWARD_REPLY_MAX_LENGTH),
});
export type ForwardReplyBody = z.infer<typeof forwardReplyBodySchema>;
