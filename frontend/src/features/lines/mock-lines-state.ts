import { MockStorage, StoredMap } from "@/lib/api/mock/stored-map";
import { MOCK_LINES, type MockLineSource } from "./mock-lines";

/** What the office changes on a line: its stops after a merge, its driver's details. */
type MockLineEdit = Partial<Omit<MockLineSource, "lineId">>;

/** Everything saved about one line, on top of the university's file (mock-lines.ts). */
interface StoredLine {
  /** A line the office added: the whole line. */
  added?: MockLineSource;
  edit?: MockLineEdit;
  deleted?: boolean;
}

const saved = new StoredMap<StoredLine>("sut.mock.lines", MockStorage.Local);

/**
 * The lines as they are now: the file's lines plus the added ones, less the deleted ones, with
 * every change applied. Read the lines through this, never MOCK_LINES.
 */
export function allMockLines(): readonly MockLineSource[] {
  if (saved.size === 0) return MOCK_LINES;
  const added = [...saved.values()].flatMap((item) => (item.added ? [item.added] : []));
  return [...MOCK_LINES, ...added].flatMap((line) => {
    const item = saved.get(line.lineId);
    return item?.deleted ? [] : [{ ...line, ...item?.edit }];
  });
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

/** Test helper. */
export function resetLinesMock(): void {
  saved.clear();
}
