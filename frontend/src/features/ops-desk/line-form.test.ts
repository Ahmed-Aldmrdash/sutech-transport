import { describe, expect, it } from "vitest";
import {
  EMPTY_LINE_FORM,
  toCreateLineBody,
  validateLineForm,
  type LineFormValues,
} from "./line-form";
import { createLineBodySchema } from "./schema";

const FILLED: LineFormValues = {
  ...EMPTY_LINE_FORM,
  code: " 99 ",
  nameAr: "خط تجريبي",
  nameEn: "Trial line",
  seats: "٢٠٠",
  morningTime: "06:30",
  returnTime: "16:30",
  stops: [
    { key: "a", time: "06:40", nameAr: "أولى", nameEn: "First" },
    { key: "b", time: "07:05", nameAr: "تانية", nameEn: "Second" },
  ],
};

describe("the new line form", () => {
  it("builds a body the server accepts, with Latin digits", () => {
    expect(validateLineForm(FILLED)).toEqual({});
    const body = createLineBodySchema.parse(toCreateLineBody(FILLED));
    expect(body.code).toBe("99");
    expect(body.total_seats).toBe(200);
    expect(body.morning_departure_time).toBe("06:30");
    expect(body.plate).toBeUndefined();
  });

  it("marks each missing or wrong field", () => {
    const errors = validateLineForm({
      ...FILLED,
      code: " ",
      seats: "0",
      morningTime: "07:10",
      returnTime: "21:00",
      stops: [
        { key: "a", time: "07:05", nameAr: "أولى", nameEn: "" },
        { key: "b", time: "07:00", nameAr: "تانية", nameEn: "Second" },
        { key: "c", time: "08:30", nameAr: "تالتة", nameEn: "Third" },
      ],
    });
    expect(errors).toEqual({
      code: "required",
      seats: "seatsInvalid",
      morningTime: "morningLate",
      returnTime: "returnRange",
      "a.nameEn": "required",
      "b.time": "timeOrder",
      "c.time": "timeLate",
    });
  });
});
