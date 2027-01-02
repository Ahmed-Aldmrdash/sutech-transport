import { recordAudit } from "@/features/admin-system/mock-log";
import { AuditAction } from "@/features/admin-system/schema";
import { requireMockActor } from "@/features/auth/mock-token";
import { allReplacements, isMockServiceDay } from "@/features/crew/mock-state";
import { localized } from "@/features/lines/mock-builders";
import {
  MOCK_SPARE_BUSES,
  allMockDriverIds,
  lineBusId,
  mockFleetBus,
  mockFleetDriver,
  spareDriverIds,
} from "@/features/lines/mock-fleet";
import {
  allMockLines,
  driverRecordOf,
  lineDriverId,
  saveDriverRecord,
  type MockDriverRecord,
} from "@/features/lines/mock-lines-state";
import { addDays, cairoNow } from "@/lib/api/mock/cairo-clock";
import { MockHttpError, registerMock } from "@/lib/api/mock/mock-server";
import { Role } from "@/lib/auth/roles";
// The fleet's day view lives in the main mock, which loads this file (a cycle used only at
// request time, never while the modules load).
import { fleetToday } from "./mock";
import { addDriverEndpoint, changeBusDriverEndpoint, updateDriverEndpoint } from "./api";
import {
  DriverErrorCode,
  LICENSE_WARNING_DAYS,
  LicenseState,
  type DriverBody,
  type FleetDriver,
} from "./schema";

/**
 * Mock only: Abu El Hol edits its drivers, adds spares and changes a bus's regular driver
 * (meeting of 2026-11-22). Records live in the lines overlay, so students, the crew pages and
 * the office all see the same driver.
 */

const HTTP = { NotFound: 404, Conflict: 409, Unprocessable: 422 } as const;
const COMPANY_ACTOR = [Role.BusCompany];

const todayOf = (now: number) => cairoNow(new Date(now)).date;

function hashOf(text: string): number {
  let hash = 0;
  for (const char of text) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return hash;
}

/**
 * Licences nobody has edited yet are made up: one ends in 20 days and one has ended, so the
 * badges show in the demo; the rest end some time in 2027.
 */
const EXPIRING_DEMO_DRIVER = lineDriverId("ln_04");
const EXPIRED_DEMO_DRIVER = lineDriverId("ln_09");

function licenseOf(driverId: string, now: number): { number: string; expiresOn: string } {
  const record = driverRecordOf(driverId);
  if (record) return { number: record.licenseNumber, expiresOn: record.licenseExpiresOn };
  const seed = hashOf(driverId);
  const today = todayOf(now);
  const expiresOn =
    driverId === EXPIRING_DEMO_DRIVER
      ? addDays(today, 20)
      : driverId === EXPIRED_DEMO_DRIVER
        ? addDays(today, -10)
        : `2027-${String(1 + (seed % 12)).padStart(2, "0")}-${String(1 + (seed % 28)).padStart(2, "0")}`;
  return { number: `DL-${String(100000 + (seed % 899999))}`, expiresOn };
}

function licenseStateOf(expiresOn: string, now: number): LicenseState {
  const today = todayOf(now);
  if (expiresOn < today) return LicenseState.Expired;
  if (expiresOn <= addDays(today, LICENSE_WARNING_DAYS)) return LicenseState.Expiring;
  return LicenseState.Ok;
}

export function toFleetDriver(driverId: string, now: number, language: string): FleetDriver {
  const driver = mockFleetDriver(driverId);
  const license = licenseOf(driverId, now);
  const editedAt = driverRecordOf(driverId)?.editedAt ?? null;
  return {
    driver_id: driverId,
    name: driver ? localized(language, driver.nameAr, driver.nameEn) : "",
    name_ar: driver?.nameAr ?? "",
    name_en: driver?.nameEn ?? "",
    phone: driver?.phone ?? "",
    license_number: license.number,
    license_expires_on: license.expiresOn,
    license_state: licenseStateOf(license.expiresOn, now),
    updated_by_company_at: editedAt === null ? null : new Date(editedAt).toISOString(),
  };
}

export function spareFleetDrivers(now: number, language: string): FleetDriver[] {
  return spareDriverIds().map((id) => toFleetDriver(id, now, language));
}

function requirePhoneFree(phone: string, exceptDriverId: string | null): void {
  const taken = allMockDriverIds().some(
    (id) => id !== exceptDriverId && mockFleetDriver(id)?.phone === phone,
  );
  if (taken) {
    throw new MockHttpError(HTTP.Conflict, DriverErrorCode.PhoneTaken, "Mobile already used.");
  }
}

function recordOf(body: DriverBody, now: number, added = false): MockDriverRecord {
  return {
    nameAr: body.name_ar,
    nameEn: body.name_en,
    phone: body.phone,
    licenseNumber: body.license_number,
    licenseExpiresOn: body.license_expires_on,
    editedAt: now,
    ...(added ? { added: true } : {}),
  };
}

/** "the mobile: 010… → 011…; the licence expiry: … → …" for the activity log. */
function changesOf(before: FleetDriver, body: DriverBody): { ar: string; en: string } | null {
  const parts: { ar: string; en: string }[] = [];
  const add = (ar: string, en: string, from: string, to: string) => {
    if (from !== to) parts.push({ ar: `${ar}: ${from} ← ${to}`, en: `${en}: ${from} → ${to}` });
  };
  add("الاسم", "name", before.name_en, body.name_en);
  add("الاسم بالعربية", "Arabic name", before.name_ar, body.name_ar);
  add("الهاتف", "mobile", before.phone, body.phone);
  add("رقم الرخصة", "licence number", before.license_number ?? "", body.license_number);
  add("انتهاء الرخصة", "licence expiry", before.license_expires_on ?? "", body.license_expires_on);
  if (parts.length === 0) return null;
  return {
    ar: parts.map((part) => part.ar).join("، "),
    en: parts.map((part) => part.en).join("; "),
  };
}

registerMock(updateDriverEndpoint, ({ params, body }, { token, language }) => {
  const account = requireMockActor(token, COMPANY_ACTOR);
  const now = Date.now();
  const id = params.driver_id;
  if (!allMockDriverIds().includes(id)) {
    throw new MockHttpError(HTTP.NotFound, DriverErrorCode.DriverNotFound, "No such driver.");
  }
  requirePhoneFree(body.phone, id);
  const before = toFleetDriver(id, now, language);
  const added = driverRecordOf(id)?.added ?? false;
  saveDriverRecord(id, recordOf(body, now, added));
  recordAudit(
    account,
    AuditAction.DriverUpdated,
    { ar: body.name_ar, en: body.name_en },
    changesOf(before, body),
    now,
  );
  return toFleetDriver(id, now, language);
});

registerMock(addDriverEndpoint, ({ body }, { token, language }) => {
  const account = requireMockActor(token, COMPANY_ACTOR);
  const now = Date.now();
  requirePhoneFree(body.phone, null);
  const id = `drv_x_${crypto.randomUUID().slice(0, 8)}`;
  saveDriverRecord(id, recordOf(body, now, true));
  recordAudit(account, AuditAction.DriverAdded, { ar: body.name_ar, en: body.name_en }, null, now);
  return toFleetDriver(id, now, language);
});

/** Drivers who drive a replacement today: they can't change bus until the day is over. */
function busyToday(now: number): Set<string> {
  const today = todayOf(now);
  return new Set(
    allReplacements()
      .filter(({ replacement }) => todayOf(replacement.at) === today)
      .map(({ replacement }) => replacement.driverId),
  );
}

/** A line's regular driver is on their own bus on a day the lines run. */
function drivesLineToday(driverId: string, now: number): boolean {
  const { date, weekday } = cairoNow(new Date(now));
  return (
    isMockServiceDay(date, weekday) &&
    allMockLines().some((line) => lineDriverId(line.lineId) === driverId)
  );
}

function driverBusy(): never {
  throw new MockHttpError(HTTP.Conflict, DriverErrorCode.DriverBusy, "Drives a bus today.");
}

registerMock(changeBusDriverEndpoint, ({ params, body }, { token, language }) => {
  const account = requireMockActor(token, COMPANY_ACTOR);
  const now = Date.now();
  const busIds = [
    ...allMockLines().map((line) => lineBusId(line.lineId)),
    ...MOCK_SPARE_BUSES.map((bus) => bus.busId),
  ];
  const bus = busIds.includes(params.bus_id) ? mockFleetBus(params.bus_id) : undefined;
  if (!bus) throw new MockHttpError(HTTP.NotFound, DriverErrorCode.BusNotFound, "No such bus.");
  const incoming = body.driver_id;
  if (!allMockDriverIds().includes(incoming)) {
    throw new MockHttpError(HTTP.NotFound, DriverErrorCode.DriverNotFound, "No such driver.");
  }
  if (incoming !== bus.driverId && drivesLineToday(incoming, now)) driverBusy();
  if (!spareDriverIds().includes(incoming)) {
    throw new MockHttpError(
      HTTP.Unprocessable,
      DriverErrorCode.DriverNotSpare,
      "Pick a spare driver without a bus.",
    );
  }
  const busy = busyToday(now);
  if (busy.has(incoming) || busy.has(bus.driverId)) driverBusy();
  // The bus's driver id stays with the bus (a line's driver is "drv_<line>"), so the two
  // drivers swap records: the spare takes the bus, the bus's driver becomes the spare.
  const outgoing = toFleetDriver(bus.driverId, now, language);
  const coming = toFleetDriver(incoming, now, language);
  const asRecord = (driver: typeof outgoing, added: boolean): MockDriverRecord => ({
    nameAr: driver.name_ar,
    nameEn: driver.name_en,
    phone: driver.phone,
    licenseNumber: driver.license_number ?? "",
    licenseExpiresOn: driver.license_expires_on ?? "",
    editedAt: now,
    ...(added ? { added: true } : {}),
  });
  const incomingWasAdded = driverRecordOf(incoming)?.added ?? false;
  saveDriverRecord(bus.driverId, asRecord(coming, false));
  saveDriverRecord(incoming, asRecord(outgoing, incomingWasAdded));
  recordAudit(
    account,
    AuditAction.BusDriverChanged,
    { ar: bus.plate, en: bus.plate },
    {
      ar: `${outgoing.name_ar} ← ${coming.name_ar}`,
      en: `${outgoing.name_en} → ${coming.name_en}`,
    },
    now,
  );
  return fleetToday(now, language);
});
