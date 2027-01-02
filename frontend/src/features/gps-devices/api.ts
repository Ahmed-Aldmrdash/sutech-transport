import { callEndpoint, type RequestOptions } from "@/lib/api/client";
import { HttpMethod, defineEndpoint } from "@/lib/api/endpoint";
import { Role } from "@/lib/auth/roles";
import {
  addGpsDeviceBodySchema,
  addedGpsDeviceSchema,
  gpsCredentialsSchema,
  gpsDeviceParamsSchema,
  gpsDeviceSchema,
  gpsDevicesSchema,
  updateGpsDeviceBodySchema,
  type AddGpsDeviceBody,
  type AddedGpsDevice,
  type GpsCredentials,
  type GpsDevice,
  type GpsDevices,
  type UpdateGpsDeviceBody,
} from "./schema";

const TAG = "gps-devices";
const OFFICE = [Role.Transport, Role.SuperAdmin];
const TRANSPORT_ONLY = [Role.Transport];

export const listGpsDevicesEndpoint = defineEndpoint({
  id: "gps.list",
  method: HttpMethod.Get,
  path: "/admin/gps-devices",
  summary:
    "The GPS units, newest first: their bus, whether each is online (a position in the last " +
    "2 minutes), stale, has never sent, or is switched off, and its last position.",
  tag: TAG,
  access: OFFICE,
  response: gpsDevicesSchema,
});

export const addGpsDeviceEndpoint = defineEndpoint({
  id: "gps.add",
  method: HttpMethod.Post,
  path: "/admin/gps-devices",
  summary:
    "Registers a unit on a bus (the Transportation office) and answers with its secret, " +
    "shown this once. The unit POSTs each position to `ingest_path` with X-Device-Id, " +
    "X-Timestamp, X-Nonce and X-Signature: base64url HMAC-SHA256(secret, device_id, method, " +
    "path, timestamp, nonce, sha256 of the body, one per line). One active unit per bus. Errors: DEVICE_ID_INVALID (422), DEVICE_EXISTS, BUS_HAS_DEVICE (409), " +
    "BUS_NOT_FOUND (404). Written to the audit log.",
  tag: TAG,
  access: TRANSPORT_ONLY,
  body: addGpsDeviceBodySchema,
  response: addedGpsDeviceSchema,
});

export const updateGpsDeviceEndpoint = defineEndpoint({
  id: "gps.update",
  method: HttpMethod.Patch,
  path: "/admin/gps-devices/{gps_device_id}",
  summary:
    "Moves a unit to another bus, renames it, or switches it off and on (a switched-off " +
    "unit's positions are refused). Errors: BUS_HAS_DEVICE (409), BUS_NOT_FOUND, " +
    "DEVICE_NOT_FOUND (404).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  params: gpsDeviceParamsSchema,
  body: updateGpsDeviceBodySchema,
  response: gpsDeviceSchema,
});

export const newGpsSecretEndpoint = defineEndpoint({
  id: "gps.newSecret",
  method: HttpMethod.Post,
  path: "/admin/gps-devices/{gps_device_id}/new-secret",
  summary:
    "A new secret for a unit (lost or leaked): the old one stops working at once. Shown this " +
    "once. Errors: DEVICE_NOT_FOUND (404).",
  tag: TAG,
  access: TRANSPORT_ONLY,
  params: gpsDeviceParamsSchema,
  response: gpsCredentialsSchema,
});

export const gpsDevicesEndpoints = [
  listGpsDevicesEndpoint,
  addGpsDeviceEndpoint,
  updateGpsDeviceEndpoint,
  newGpsSecretEndpoint,
] as const;

export function listGpsDevices(options?: RequestOptions): Promise<GpsDevices> {
  return callEndpoint(listGpsDevicesEndpoint, {}, options);
}
export function addGpsDevice(body: AddGpsDeviceBody): Promise<AddedGpsDevice> {
  return callEndpoint(addGpsDeviceEndpoint, { body });
}
export function updateGpsDevice(id: string, body: UpdateGpsDeviceBody): Promise<GpsDevice> {
  return callEndpoint(updateGpsDeviceEndpoint, { params: { gps_device_id: id }, body });
}
export function newGpsSecret(id: string): Promise<GpsCredentials> {
  return callEndpoint(newGpsSecretEndpoint, { params: { gps_device_id: id } });
}
