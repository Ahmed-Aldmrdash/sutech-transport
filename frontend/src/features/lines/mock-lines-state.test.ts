import { afterEach, describe, expect, it } from "vitest";
import { findMockLine } from "./mock-builders";
import { MOCK_LINES } from "./mock-lines";
import {
  addMockLine,
  allMockLines,
  deleteMockLine,
  editMockLine,
  resetLinesMock,
} from "./mock-lines-state";
import { lineDriverId, mockFleetDriver } from "./mock-fleet";

const first = MOCK_LINES[0];
if (!first) throw new Error("no lines");

describe("the saved changes on top of the lines file", () => {
  afterEach(resetLinesMock);

  it("is the file as it is while nothing changed", () => {
    expect(allMockLines()).toEqual(MOCK_LINES);
  });

  it("adds a line that everything can find", () => {
    addMockLine({ ...first, lineId: "ln_new", code: "99" });
    expect(allMockLines()).toHaveLength(MOCK_LINES.length + 1);
    expect(findMockLine("ln_new")?.code).toBe("99");
    expect(mockFleetDriver(lineDriverId("ln_new"))?.phone).toBe(first.driver.phone);
  });

  it("applies changes one on top of the other, to added lines too", () => {
    addMockLine({ ...first, lineId: "ln_new", code: "99" });
    for (const lineId of [first.lineId, "ln_new"]) {
      editMockLine(lineId, { plate: "A 1" });
      editMockLine(lineId, { seatsAvailable: 2 });
      expect(findMockLine(lineId)).toMatchObject({ plate: "A 1", seatsAvailable: 2 });
    }
    expect(MOCK_LINES[0]?.plate).toBe(first.plate);
  });

  it("drops deleted lines", () => {
    addMockLine({ ...first, lineId: "ln_new", code: "99" });
    deleteMockLine(first.lineId);
    deleteMockLine("ln_new");
    expect(findMockLine(first.lineId)).toBeUndefined();
    expect(findMockLine("ln_new")).toBeUndefined();
    expect(allMockLines()).toHaveLength(MOCK_LINES.length - 1);
  });
});
