import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { listAudit } from "@/features/admin-system/api";
import { resetAudit } from "@/features/admin-system/mock-log";
import { login, requestOtp } from "@/features/auth/api";
import { resetAuthMock } from "@/features/auth/mock";
import { getCrewToday, startTrip } from "@/features/crew/api";
import { resetCrewMock } from "@/features/crew/mock-state";
import { TripDirection } from "@/features/trips/schema";
import { sendReplacement } from "@/features/emergencies/api";
import { ReplacementReason } from "@/features/emergencies/schema";
import { getLine } from "@/features/lines/api";
import { resetLinesMock } from "@/features/lines/mock-lines-state";
import { getOpsFleet } from "@/features/ops-desk/api";
import { ServerErrorCode, isApiError, type ApiError } from "@/lib/api/errors";
import { tokenStore } from "@/lib/api/token-store";
import { addDriver, changeBusDriver, getFleet, updateDriver } from "./api";
import { DriverErrorCode, LicenseState, type DriverBody, type FleetDriver } from "./schema";

async function errorOf(promise: Promise<unknown>): Promise<ApiError> {
  const caught: unknown = await promise.then(
    () => null,
    (error: unknown) => error,
  );
  if (!isApiError(caught)) throw new Error("expected an ApiError");
  return caught;
}

async function signIn(identifier: string) {
  const challenge = await requestOtp(identifier);
  await login(identifier, challenge.demo_code ?? "");
}

function bodyOf(driver: FleetDriver, change: Partial<DriverBody> = {}): DriverBody {
  const { name_ar, name_en, phone, license_number, license_expires_on } = driver;
  return {
    name_ar,
    name_en,
    phone,
    license_number: license_number ?? "",
    license_expires_on: license_expires_on ?? "",
    ...change,
  };
}

const LINE_7_DRIVER = "drv_ln_07";
/** 7 AM in Cairo on a day the lines run, and on a Friday. */
const SUNDAY = Date.parse("2026-11-08T05:00:00Z");
const FRIDAY = Date.parse("2026-11-13T05:00:00Z");

beforeEach(() => {
  resetAuthMock();
  resetCrewMock();
  resetLinesMock();
  resetAudit();
});
afterEach(() => {
  tokenStore.set(null);
  vi.useRealTimers();
});

describe("Abu El Hol edits its drivers (mock server)", () => {
  it("shows licences ending soon or ended", async () => {
    await signIn("BUS-1001");
    const fleet = await getFleet();
    const states = fleet.items.map((bus) => bus.driver?.license_state);
    expect(states).toContain(LicenseState.Expiring);
    expect(states).toContain(LicenseState.Expired);
    expect(fleet.spare_drivers.length).toBeGreaterThanOrEqual(2);
  });

  it("edits a line's driver: the office sees who changed it and students see the mobile", async () => {
    await signIn("BUS-1001");
    const fleet = await getFleet();
    const driver = fleet.items.find((bus) => bus.driver?.driver_id === LINE_7_DRIVER)?.driver;
    if (!driver) throw new Error("line 7's driver is missing");
    const saved = await updateDriver(LINE_7_DRIVER, bodyOf(driver, { phone: "01000009077" }));
    expect(saved.phone).toBe("01000009077");
    expect(saved.updated_by_company_at).not.toBeNull();

    await signIn("TRN-1001");
    const office = await getOpsFleet();
    const bus = office.items.find((item) => item.driver?.driver_id === LINE_7_DRIVER);
    expect(bus?.driver_phone).toBe("01000009077");
    expect(bus?.driver?.updated_by_company_at).not.toBeNull();
    expect((await errorOf(updateDriver(LINE_7_DRIVER, bodyOf(driver)))).code).toBe(
      ServerErrorCode.Forbidden,
    );

    // Seif rides line 7, so he gets the driver's mobile.
    await signIn("240100102");
    expect((await getLine("ln_07")).bus?.driver?.phone).toBe("01000009077");

    await signIn("ADM-1001");
    const log = await listAudit();
    const entry = log.items.find((item) => item.action === "driver_updated");
    expect(entry?.detail).toContain("01000009077");
  });

  it("refuses a mobile another driver has", async () => {
    await signIn("BUS-1001");
    const fleet = await getFleet();
    const [first, second] = fleet.items;
    if (!first?.driver || !second?.driver) throw new Error("fleet too small");
    expect(
      (
        await errorOf(
          updateDriver(
            first.driver.driver_id,
            bodyOf(first.driver, { phone: second.driver.phone }),
          ),
        )
      ).code,
    ).toBe(DriverErrorCode.PhoneTaken);
  });

  it("adds a spare driver and puts them on a bus; the bus's driver becomes a spare", async () => {
    await signIn("BUS-1001");
    const added = await addDriver({
      name_ar: "سواق جديد",
      name_en: "New Driver",
      phone: "01000009099",
      license_number: "DL-99",
      license_expires_on: "2028-01-01",
    });
    expect((await getFleet()).spare_drivers.map((d) => d.driver_id)).toContain(added.driver_id);

    const fleet = await changeBusDriver("bus_ln_07", { driver_id: added.driver_id });
    const bus = fleet.items.find((item) => item.bus_id === "bus_ln_07");
    expect(bus?.driver?.phone).toBe("01000009099");
    expect(fleet.spare_drivers.some((d) => d.name_en === "Kamal Ezzat")).toBe(true);
  });

  it("won't take a line's driver off their bus on a day it runs", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const move = () => errorOf(changeBusDriver("bus_ln_07", { driver_id: "drv_ln_05" }));

    vi.setSystemTime(SUNDAY);
    await signIn("BUS-1001");
    expect((await move()).code).toBe(DriverErrorCode.DriverBusy);

    // No lines on Friday, but only a spare driver can take a bus.
    vi.setSystemTime(FRIDAY);
    await signIn("BUS-1001");
    expect((await move()).code).toBe(DriverErrorCode.DriverNotSpare);
  });

  it("won't move a spare driver who drives a replacement today", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(SUNDAY);
    await signIn("DRV-1001");
    const trip = (await getCrewToday()).trips.find(
      (item) => item.direction === TripDirection.Outbound,
    );
    if (!trip) throw new Error("no outbound trip");
    await startTrip(trip.trip_id);
    await signIn("TRN-1001");
    await sendReplacement(trip.trip_id, {
      bus_id: null,
      driver_id: "drv_spare_4",
      reason: ReplacementReason.Other,
      note: "Covers line 7 today",
      sos_id: null,
    });

    await signIn("BUS-1001");
    expect((await errorOf(changeBusDriver("bus_ln_05", { driver_id: "drv_spare_4" }))).code).toBe(
      DriverErrorCode.DriverBusy,
    );
  });
});
