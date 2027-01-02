import { z } from "zod";
import { isoDateTime } from "@/lib/api/iso-datetime";
import { geoPointSchema } from "@/features/lines/schema";

/**
 * The GPS units fitted in the buses. Each one signs its position with its own secret, which the
 * server derives from a master key: the office registers a unit, reads its secret once and
 * gives it to whoever installs it. A lost or leaked secret is replaced with a new one.
 */
export const GpsDeviceState = {
  /** Sent a position in the last 2 minutes. */
  Online: "online",
  /** Sent before, but not in the last 2 minutes. */
  Stale: "stale",
  /** Registered, never sent anything yet. */
  Never: "never",
  /** Switched off by the office: its positions are refused. */
  Off: "off",
} as const;
export type GpsDeviceState = (typeof GpsDeviceState)[keyof typeof GpsDeviceState];

export const GpsErrorCode = {
  DeviceIdInvalid: "DEVICE_ID_INVALID",
  DeviceExists: "DEVICE_EXISTS",
  BusHasDevice: "BUS_HAS_DEVICE",
  BusNotFound: "BUS_NOT_FOUND",
  DeviceNotFound: "DEVICE_NOT_FOUND",
} as const;
export type GpsErrorCode = (typeof GpsErrorCode)[keyof typeof GpsErrorCode];

export const DEVICE_ID_PATTERN = /^[A-Za-z0-9_-]{3,64}$/;

export const gpsDeviceSchema = z.object({
  gps_device_id: z.string(),
  /** The unit's own ID (IMEI or serial), as it sends it. */
  device_id: z.string(),
  label: z.string().nullable(),
  active: z.boolean(),
  state: z.enum(GpsDeviceState),
  bus: z.object({ bus_id: z.string(), plate: z.string() }).nullable(),
  last_seen_at: isoDateTime().nullable(),
  last_location: geoPointSchema.nullable(),
  created_at: isoDateTime(),
  key_version: z.number().int().positive(),
});
export type GpsDevice = z.infer<typeof gpsDeviceSchema>;

export const gpsDevicesSchema = z.object({
  items: z.array(gpsDeviceSchema),
  online: z.number().int().nonnegative(),
  /** Where the units send their positions, under the API. */
  ingest_path: z.string(),
});
export type GpsDevices = z.infer<typeof gpsDevicesSchema>;

export const gpsCredentialsSchema = z.object({
  device_id: z.string(),
  /** Shown once; the server can make it again only as a new secret. */
  secret: z.string(),
  ingest_path: z.string(),
});
export type GpsCredentials = z.infer<typeof gpsCredentialsSchema>;

export const addGpsDeviceBodySchema = z.object({
  device_id: z.string().regex(DEVICE_ID_PATTERN),
  bus_id: z.string().min(1),
  label: z.string().max(120).optional(),
});
export type AddGpsDeviceBody = z.infer<typeof addGpsDeviceBodySchema>;

export const addedGpsDeviceSchema = gpsDeviceSchema.extend({ credentials: gpsCredentialsSchema });
export type AddedGpsDevice = z.infer<typeof addedGpsDeviceSchema>;

export const gpsDeviceParamsSchema = z.object({ gps_device_id: z.string().min(1) });

export const updateGpsDeviceBodySchema = z.object({
  bus_id: z.string().min(1).optional(),
  label: z.string().max(120).optional(),
  is_active: z.boolean().optional(),
});
export type UpdateGpsDeviceBody = z.infer<typeof updateGpsDeviceBodySchema>;
