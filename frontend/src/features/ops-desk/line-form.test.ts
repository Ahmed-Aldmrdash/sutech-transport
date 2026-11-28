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
  plate: "ت ج ر 1099",
  driverAr: "سواق تجريبي",
  driverEn: "Trial Driver",
  phone: "٠١٠٠٠٠٠٩٩٠١",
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
    expect(body.driver.phone).toBe("01000009901");
  });

  it("marks each missing or wrong field", () => {
    const errors = validateLineForm({
      ...FILLED,
      code: " ",
      phone: "0100",
      stops: [
        { key: "a", time: "07:05", nameAr: "أولى", nameEn: "" },
        { key: "b", time: "07:00", nameAr: "تانية", nameEn: "Second" },
        { key: "c", time: "08:30", nameAr: "تالتة", nameEn: "Third" },
      ],
    });
    expect(errors).toEqual({
      code: "required",
      phone: "phoneInvalid",
      "a.nameEn": "required",
      "b.time": "timeOrder",
      "c.time": "timeLate",
    });
  });
});
