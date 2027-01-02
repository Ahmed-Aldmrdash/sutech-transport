import { requireMockActor, requireMockOffice } from "@/features/auth/mock-token";
import { fleetToday } from "@/features/event-buses/mock";
import { MockHttpError, registerMock } from "@/lib/api/mock/mock-server";
import { Role } from "@/lib/auth/roles";
import {
  addGpsDeviceEndpoint,
  listGpsDevicesEndpoint,
  newGpsSecretEndpoint,
  updateGpsDeviceEndpoint,
} from "./api";
import { GpsDeviceState, GpsErrorCode, type GpsCredentials, type GpsDevice } from "./schema";

/** GPS units registered in this mock session; kept until the page reloads. */
const INGEST_PATH = "/api/v1/gps/ingest";
const HTTP = { NotFound: 404, Conflict: 409 };
const devices: GpsDevice[] = [];

function refuse(status: number, code: string): never {
  throw new MockHttpError(status, code, code);
}

function busById(busId: string): { bus_id: string; plate: string } {
  const bus = fleetToday(Date.now(), "en").items.find((item) => item.bus_id === busId);
  if (!bus) refuse(HTTP.NotFound, GpsErrorCode.BusNotFound);
  return { bus_id: bus.bus_id, plate: bus.plate };
}

function credentials(device: GpsDevice): GpsCredentials {
  const random = crypto.randomUUID().replace(/-/g, "");
  return { device_id: device.device_id, secret: `mock-${random}`, ingest_path: INGEST_PATH };
}

function requireDevice(id: string): GpsDevice {
  const device = devices.find((item) => item.gps_device_id === id);
  if (!device) refuse(HTTP.NotFound, GpsErrorCode.DeviceNotFound);
  return device;
}

function busTaken(busId: string, except: string | null): boolean {
  return devices.some((d) => d.active && d.bus?.bus_id === busId && d.gps_device_id !== except);
}

registerMock(listGpsDevicesEndpoint, (_input, { token }) => {
  requireMockOffice(token, [Role.Transport]);
  return {
    items: devices,
    online: devices.filter((d) => d.state === GpsDeviceState.Online).length,
    ingest_path: INGEST_PATH,
  };
});

registerMock(addGpsDeviceEndpoint, ({ body }, { token }) => {
  requireMockActor(token, [Role.Transport]);
  if (devices.some((d) => d.device_id === body.device_id)) {
    refuse(HTTP.Conflict, GpsErrorCode.DeviceExists);
  }
  const bus = busById(body.bus_id);
  if (busTaken(bus.bus_id, null)) refuse(HTTP.Conflict, GpsErrorCode.BusHasDevice);
  const device: GpsDevice = {
    gps_device_id: crypto.randomUUID(),
    device_id: body.device_id,
    label: body.label?.trim() || null,
    active: true,
    state: GpsDeviceState.Never,
    bus,
    last_seen_at: null,
    last_location: null,
    created_at: new Date().toISOString(),
    key_version: 1,
  };
  devices.unshift(device);
  return { ...device, credentials: credentials(device) };
});

registerMock(updateGpsDeviceEndpoint, ({ params, body }, { token }) => {
  requireMockActor(token, [Role.Transport]);
  const device = requireDevice(params.gps_device_id);
  if (body.bus_id !== undefined) {
    const bus = busById(body.bus_id);
    if (busTaken(bus.bus_id, device.gps_device_id)) {
      refuse(HTTP.Conflict, GpsErrorCode.BusHasDevice);
    }
    device.bus = bus;
  }
  if (body.label !== undefined) device.label = body.label.trim() || null;
  if (body.is_active !== undefined) {
    device.active = body.is_active;
    device.state = body.is_active
      ? device.last_seen_at
        ? GpsDeviceState.Stale
        : GpsDeviceState.Never
      : GpsDeviceState.Off;
  }
  return device;
});

registerMock(newGpsSecretEndpoint, ({ params }, { token }) => {
  requireMockActor(token, [Role.Transport]);
  const device = requireDevice(params.gps_device_id);
  device.key_version += 1;
  return credentials(device);
});
