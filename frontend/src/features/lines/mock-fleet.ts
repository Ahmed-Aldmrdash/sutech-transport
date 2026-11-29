import { type MockDriverSource, type MockLineSource } from "./mock-lines";
import {
  addedDriverIds,
  allMockLines,
  driverRecordOf,
  findStoredMockLine,
  lineDriverId,
} from "./mock-lines-state";
import { BusType } from "./schema";

/**
 * Mock only: the buses and drivers the Transportation office can send when a bus breaks down
 * or a driver can't drive. Each line's own bus and driver come from the Abu El Hol drivers
 * list; the spares here are made up until Abu El Hol says which buses stand by at the garage.
 */
export interface MockFleetDriver extends MockDriverSource {
  driverId: string;
}

export interface MockFleetBus {
  busId: string;
  busType: BusType;
  plate: string;
  /** The driver who comes with this bus. */
  driverId: string;
}

const SPARE_DRIVERS: readonly MockFleetDriver[] = [
  {
    driverId: "drv_spare_1",
    nameAr: "سيد عبد الحميد",
    nameEn: "Sayed Abdelhamid",
    phone: "01000005001",
  },
  { driverId: "drv_spare_2", nameAr: "رضا منصور", nameEn: "Reda Mansour", phone: "01000005002" },
  { driverId: "drv_spare_3", nameAr: "أشرف جمال", nameEn: "Ashraf Gamal", phone: "01000005003" },
  { driverId: "drv_spare_4", nameAr: "هاني فوزي", nameEn: "Hany Fawzy", phone: "01000005004" },
  { driverId: "drv_spare_5", nameAr: "وليد سعيد", nameEn: "Walid Said", phone: "01000005005" },
];

/** Spare buses at the Abu El Hol garage, each with its own driver. */
export const MOCK_SPARE_BUSES: readonly MockFleetBus[] = [
  { busId: "bus_spare_1", busType: BusType.Coaster, plate: "ن ص ط 7120", driverId: "drv_spare_1" },
  { busId: "bus_spare_2", busType: BusType.LargeBus, plate: "ل م ج 6604", driverId: "drv_spare_2" },
  { busId: "bus_spare_3", busType: BusType.Minibus, plate: "ب ع ر 3385", driverId: "drv_spare_3" },
];

/** Spare drivers with no bus of their own at the start of the demo. */
const STARTING_SPARE_DRIVER_IDS: readonly string[] = ["drv_spare_4", "drv_spare_5"];

/** Spare drivers with no bus of their own, for when only the driver has to change. */
export function spareDriverIds(): string[] {
  return [...STARTING_SPARE_DRIVER_IDS, ...addedDriverIds()];
}

export const lineBusId = (lineId: string) => `bus_${lineId}`;
export { lineDriverId };

/** The line a fleet ID like "bus_ln_07" or "drv_ln_07" belongs to, deleted or not. */
function lineOfFleetId(id: string, idOf: (lineId: string) => string) {
  const line = findStoredMockLine(id.slice(idOf("").length));
  return line && idOf(line.lineId) === id ? line : undefined;
}

export function mockFleetBus(busId: string): MockFleetBus | undefined {
  const spare = MOCK_SPARE_BUSES.find((bus) => bus.busId === busId);
  if (spare) return spare;
  const line = lineOfFleetId(busId, lineBusId);
  return line
    ? { busId, busType: line.busType, plate: line.plate, driverId: lineDriverId(line.lineId) }
    : undefined;
}

export function mockFleetDriver(driverId: string): MockFleetDriver | undefined {
  // A line's driver already carries Abu El Hol's edits (see mock-lines-state).
  const line = lineOfFleetId(driverId, lineDriverId);
  if (line) return { driverId, ...line.driver };
  const record = driverRecordOf(driverId);
  if (record)
    return { driverId, nameAr: record.nameAr, nameEn: record.nameEn, phone: record.phone };
  return SPARE_DRIVERS.find((driver) => driver.driverId === driverId);
}

/** Every driver Abu El Hol has: each line's, the spare buses', and the spares without a bus. */
export function allMockDriverIds(): string[] {
  return [
    ...allMockLines().map((line) => lineDriverId(line.lineId)),
    ...MOCK_SPARE_BUSES.map((bus) => bus.driverId),
    ...spareDriverIds(),
  ];
}

/** The line as it runs with another bus or driver: what students and guardians are shown. */
export function withFleet(
  line: MockLineSource,
  bus: MockFleetBus,
  driver: MockFleetDriver,
): MockLineSource {
  const { nameAr, nameEn, phone } = driver;
  return { ...line, busType: bus.busType, plate: bus.plate, driver: { nameAr, nameEn, phone } };
}
