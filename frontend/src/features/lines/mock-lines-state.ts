import { MockStorage, StoredMap } from "@/lib/api/mock/stored-map";
import { MOCK_LINES, type MockDriverSource, type MockLineSource } from "./mock-lines";

/** What the office changes on a line: its stops after a merge, its driver's details. */
type MockLineEdit = Partial<Omit<MockLineSource, "lineId">>;

/** Everything saved about one line, on top of the university's file (mock-lines.ts). */
interface StoredLine {
  /** A line the office added: the whole line. */
  added?: MockLineSource;
  edit?: MockLineEdit;
  deleted?: boolean;
}

/** A student the office moved to another line by merging, for their notification. */
interface MockLineMove {
  moveId: string;
  userId: string;
  at: number;
  lineCode: string;
  /** The stop they ride from now: its time and names. */
  stop: { time: string; nameAr: string; nameEn: string };
}

/**
 * A driver as Abu El Hol last saved them: a line's regular driver, a spare, or one they added.
 * The line's driver id is `drv_<lineId>`, whoever drives it.
 */
export interface MockDriverRecord extends MockDriverSource {
  licenseNumber: string;
  /** "YYYY-MM-DD". */
  licenseExpiresOn: string;
  /** When Abu El Hol last saved it. */
  editedAt: number;
  /** A spare driver Abu El Hol added (not on the starting lists). */
  added?: boolean;
}

const saved = new StoredMap<StoredLine>("sut.mock.lines", MockStorage.Local);
const moves = new StoredMap<MockLineMove>("sut.mock.line-moves", MockStorage.Local);
const drivers = new StoredMap<MockDriverRecord>("sut.mock.drivers", MockStorage.Local);

export const lineDriverId = (lineId: string) => `drv_${lineId}`;

export function driverRecordOf(driverId: string): MockDriverRecord | undefined {
  return drivers.get(driverId);
}

export function saveDriverRecord(driverId: string, record: MockDriverRecord): void {
  drivers.set(driverId, record);
}

/** Spare drivers Abu El Hol added, oldest first. */
export function addedDriverIds(): string[] {
  return [...drivers.entries()]
    .filter(([, record]) => record.added)
    .sort(([, a], [, b]) => a.editedAt - b.editedAt)
    .map(([id]) => id);
}

/** The line with its driver as Abu El Hol last saved them. */
function withDriver(line: MockLineSource): MockLineSource {
  const record = drivers.get(lineDriverId(line.lineId));
  if (!record) return line;
  const { nameAr, nameEn, phone } = record;
  return { ...line, driver: { nameAr, nameEn, phone } };
}

/**
 * The lines as they are now: the file's lines plus the added ones, less the deleted ones, with
 * every change applied. Read the lines through this, never MOCK_LINES.
 */
export function allMockLines(): readonly MockLineSource[] {
  if (saved.size === 0 && drivers.size === 0) return MOCK_LINES;
  const added = [...saved.values()].flatMap((item) => (item.added ? [item.added] : []));
  return [...MOCK_LINES, ...added].flatMap((line) => {
    const item = saved.get(line.lineId);
    return item?.deleted ? [] : [withDriver({ ...line, ...item?.edit })];
  });
}

/**
 * A line even after the office deleted it, for records made while it ran (requests,
 * emergencies, violations). Never offer a line found only here.
 */
export function findStoredMockLine(lineId: string): MockLineSource | undefined {
  const item = saved.get(lineId);
  const line = item?.added ?? MOCK_LINES.find((source) => source.lineId === lineId);
  return line ? withDriver({ ...line, ...item?.edit }) : undefined;
}

export function addMockLine(line: MockLineSource): void {
  saved.set(line.lineId, { added: line });
}

export function editMockLine(lineId: string, edit: MockLineEdit): void {
  const item = saved.get(lineId);
  saved.set(lineId, { ...item, edit: { ...item?.edit, ...edit } });
}

export function deleteMockLine(lineId: string): void {
  saved.set(lineId, { ...saved.get(lineId), deleted: true });
}

export function saveLineMove(move: MockLineMove): void {
  moves.set(move.moveId, move);
}

export function lineMovesOf(userId: string): MockLineMove[] {
  return [...moves.values()].filter((move) => move.userId === userId);
}

/** Test helper. */
export function resetLinesMock(): void {
  saved.clear();
  moves.clear();
  drivers.clear();
}
