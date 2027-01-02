import type { DownloadedFile } from "@/lib/api/client";
import type { SheetKind } from "./api";

/**
 * Mock mode only: the same template the server makes (English | Arabic headers and an
 * example row), made in the browser. Loaded on demand so the library stays out of live pages.
 */
const HEADERS: Record<SheetKind, readonly (readonly [string, string])[]> = {
  students: [
    ["student_id", "رقم الطالب"],
    ["name_en", "الاسم بالإنجليزية"],
    ["name_ar", "الاسم بالعربية"],
    ["email", "البريد الإلكتروني"],
    ["phone", "رقم الموبايل"],
    ["faculty", "الكلية بالإنجليزية"],
    ["faculty_ar", "الكلية بالعربية"],
    ["level", "الفرقة"],
    ["guardian_name", "اسم ولي الأمر بالإنجليزية"],
    ["guardian_name_ar", "اسم ولي الأمر بالعربية"],
    ["guardian_phone", "موبايل ولي الأمر"],
  ],
  drivers: [
    ["name_ar", "الاسم بالعربية"],
    ["name_en", "الاسم بالإنجليزية"],
    ["phone", "رقم الهاتف"],
    ["national_id", "الرقم القومي"],
    ["license_number", "رقم الرخصة"],
    ["license_expires_on", "تاريخ انتهاء الرخصة"],
  ],
};

const EXAMPLE: Record<SheetKind, readonly string[]> = {
  students: [
    "240100123",
    "Omar Khaled Ali",
    "عمر خالد علي",
    "240100123@sut.edu.eg",
    "01000009101",
    "Engineering",
    "الهندسة",
    "2",
    "Khaled Ali",
    "خالد علي",
    "01000009102",
  ],
  drivers: [
    "محمود سيد حسن",
    "Mahmoud Sayed Hassan",
    "01000009103",
    "28501011234567",
    "L-55821",
    "2027-09-30",
  ],
};

export async function buildMockTemplate(
  kind: SheetKind,
  fileName: string,
): Promise<DownloadedFile> {
  const { default: writeXlsxFile } = await import("write-excel-file/browser");
  const header = HEADERS[kind].map(([en, ar]) => ({
    value: `${en} | ${ar}`,
    fontWeight: "bold" as const,
    color: "#FFFFFF",
    backgroundColor: "#58286E",
  }));
  const example = EXAMPLE[kind].map((value) => ({ value, type: String }));
  const blob = await writeXlsxFile([header, example], {
    sheet: kind === "students" ? "Students" : "Drivers",
    columns: header.map(() => ({ width: 24 })),
    stickyRowsCount: 1,
  }).toBlob();
  return { blob, fileName };
}
