import { MockStorage, StoredMap } from "@/lib/api/mock/stored-map";
import { MOCK_LINES, type MockDriverSource, type MockLineSource } from "./mock-lines";

/**
 * Mock only: what the Transportation office and Abu El Hol changed on the university's lines
 * (lines added, deleted or merged, a line's driver edited). Kept in localStorage like the rest
 * of the mock, laid over the fixed list in `mock-lines.ts`. Every mock reads lines through
 * `allMockLines()` / `findMockLine()`, never `MOCK_LINES` directly.
 */

/** A made-up rider who fills a seat; stored once a merge moves them between lines. */
export interface MockStoredFiller {
  studentId: string;
  nameAr: string;
  nameEn: string;
  identifier: string;
  stopOrder: number;
}

interface MockLineChange {
  /** The line as it now is (a whole new line, or a changed university line). */
  line?: MockLineSource;
  /** A line the office added (not in the university's list). */
  added?: boolean;
  deleted?: boolean;
  /**
   * Once a merge touched the line, its made-up riders are kept here instead of being made up
   * from the free-seat count, so the ones who moved stay on their new line.
   */
  fillers?: MockStoredFiller[];
  /** When Abu El Hol last edited the line's driver. */
  driverEditedAt?: number;
}

/** A rider a merge moved to another line, for their (and their guardians') notification. */
interface MockLineMove {
  moveId: string;
  at: number;
  fromCode: string;
  toLineId: string;
  toCode: string;
  toName: { ar: string; en: string };
  stopName: { ar: string; en: string };
  pickupTime: string;
}

const changes = new StoredMap<MockLineChange>("sut.mock.lines", MockStorage.Local);
const moves = new StoredMap<MockLineMove[]>("sut.mock.line-moves", MockStorage.Local);

export function recordLineMove(userId: string, move: MockLineMove): void {
  moves.set(userId, [...(moves.get(userId) ?? []), move]);
}

export function lineMovesOf(userId: string): MockLineMove[] {
  return moves.get(userId) ?? [];
}

function applied(base: MockLineSource): MockLineSource {
  return changes.get(base.lineId)?.line ?? base;
}

/** Every line running this term, in the university's order, then the ones the office added. */
export function allMockLines(): MockLineSource[] {
  const lines = MOCK_LINES.filter((line) => !changes.get(line.lineId)?.deleted).map(applied);
  for (const [lineId, change] of changes.entries()) {
    if (change.added && !change.deleted && change.line && lineId === change.line.lineId) {
      lines.push(change.line);
    }
  }
  return lines;
}

/** A running line by id (a deleted line is gone). */
export function findMockLine(lineId: string): MockLineSource | undefined {
  return allMockLines().find((line) => line.lineId === lineId);
}

export function isMockLineCodeTaken(code: string): boolean {
  const wanted = code.trim().toLowerCase();
  return allMockLines().some((line) => line.code.toLowerCase() === wanted);
}

export function addMockLine(line: MockLineSource): void {
  changes.set(line.lineId, { line, added: true, fillers: [] });
}

export function deleteMockLine(lineId: string): void {
  changes.set(lineId, { ...changes.get(lineId), deleted: true });
}

/** Saves a changed line (stops after a merge, its free seats) and its made-up riders. */
export function saveMockLine(line: MockLineSource, fillers?: MockStoredFiller[]): void {
  const before = changes.get(line.lineId);
  changes.set(line.lineId, { ...before, line, ...(fillers ? { fillers } : {}) });
}

/** The line's made-up riders after a merge; undefined while they are still made up. */
export function storedFillersOf(lineId: string): MockStoredFiller[] | undefined {
  return changes.get(lineId)?.fillers;
}

/** Abu El Hol changed the line's own driver. */
export function saveMockLineDriver(lineId: string, driver: MockDriverSource, at: number): void {
  const line = findMockLine(lineId);
  if (!line) return;
  changes.set(lineId, { ...changes.get(lineId), line: { ...line, driver }, driverEditedAt: at });
}

export function lineDriverEditedAt(lineId: string): number | null {
  return changes.get(lineId)?.driverEditedAt ?? null;
}

/** Test helper: back to the university's lines. */
export function resetMockLines(): void {
  changes.clear();
  moves.clear();
}
