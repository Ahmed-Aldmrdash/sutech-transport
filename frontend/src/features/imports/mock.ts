import { requireMockActor } from "@/features/auth/mock-token";
import { MockHttpError, registerMock } from "@/lib/api/mock/mock-server";
import { Role } from "@/lib/auth/roles";
import {
  driversTemplateEndpoint,
  importDriversEndpoint,
  importStudentsEndpoint,
  studentsTemplateEndpoint,
} from "./api";
import { ImportAction, SheetErrorCode, type ImportResult, type ImportRow } from "./schema";

/**
 * Mock mode reads a .csv sheet in the browser with the server's main checks (ID, name, phone);
 * an .xlsx gets a fixed preview, since reading Excel needs the server. Nothing is stored.
 */
const HTTP_UNPROCESSABLE = 422;
const PHONE = /^01[0125]\d{8}$/;
const KNOWN_STUDENTS = new Set(["240100101", "240100102"]);

function decode(base64: string): string {
  try {
    return new TextDecoder().decode(Uint8Array.from(atob(base64), (c) => c.charCodeAt(0)));
  } catch {
    throw new MockHttpError(HTTP_UNPROCESSABLE, SheetErrorCode.Unreadable, "Unreadable file");
  }
}

function csvRows(text: string): string[][] {
  return text
    .replace(/^\uFEFF/, "")
    .split(/\r?\n/)
    .map((line) => line.split(",").map((cell) => cell.trim()))
    .filter((cells) => cells.some(Boolean));
}

function result(rows: ImportRow[], dryRun: boolean): ImportResult {
  const count = (action: ImportAction) => rows.filter((r) => r.action === action).length;
  return {
    dry_run: dryRun,
    summary: {
      total: rows.length,
      create: count(ImportAction.Create),
      update: count(ImportAction.Update),
      unchanged: count(ImportAction.Unchanged),
      error: count(ImportAction.Error),
    },
    rows,
    guardians_created: rows.filter((r) => r.changes.includes("guardian_created")).length,
  };
}

function studentRow(row: number, cells: readonly string[]): ImportRow {
  const [id = "", nameEn = "", nameAr = "", , phone = ""] = cells;
  const errors: string[] = [];
  if (!/^\d{9}$/.test(id)) errors.push("ID_INVALID");
  if (!nameEn) errors.push("NAME_MISSING");
  const known = KNOWN_STUDENTS.has(id);
  if (phone && !PHONE.test(phone)) errors.push("PHONE_INVALID");
  else if (!phone && !known) errors.push("PHONE_MISSING");
  const name = nameAr || nameEn;
  if (errors.length > 0)
    return { row, key: id, name, action: ImportAction.Error, errors, changes: [] };
  return known
    ? { row, key: id, name, action: ImportAction.Update, errors: [], changes: ["phone"] }
    : { row, key: id, name, action: ImportAction.Create, errors: [], changes: [] };
}

function driverRow(row: number, cells: readonly string[]): ImportRow {
  const [nameAr = "", , phone = "", nationalId = "", license = ""] = cells;
  const errors: string[] = [];
  if (!nameAr) errors.push("NAME_MISSING");
  if (!PHONE.test(phone)) errors.push("PHONE_INVALID");
  if (nationalId && !/^\d{14}$/.test(nationalId)) errors.push("NATIONAL_ID_INVALID");
  if (!license) errors.push("LICENSE_MISSING");
  const key = license || phone;
  if (errors.length > 0) {
    return { row, key, name: nameAr, action: ImportAction.Error, errors, changes: [] };
  }
  return { row, key, name: nameAr, action: ImportAction.Create, errors: [], changes: [] };
}

const SAMPLE_STUDENTS: ImportRow[] = [
  {
    row: 2,
    key: "240100123",
    name: "عمر خالد علي",
    action: ImportAction.Create,
    errors: [],
    changes: ["guardian_created"],
  },
  {
    row: 3,
    key: "240100101",
    name: "زياد محمد",
    action: ImportAction.Update,
    errors: [],
    changes: ["email", "level"],
  },
  {
    row: 4,
    key: "24010",
    name: "سارة أحمد",
    action: ImportAction.Error,
    errors: ["ID_INVALID"],
    changes: [],
  },
];
const SAMPLE_DRIVERS: ImportRow[] = [
  {
    row: 2,
    key: "L-55821",
    name: "محمود سيد حسن",
    action: ImportAction.Create,
    errors: [],
    changes: [],
  },
  {
    row: 3,
    key: "01112",
    name: "حسن علي",
    action: ImportAction.Error,
    errors: ["PHONE_INVALID"],
    changes: [],
  },
];

function read(
  fileName: string,
  base64: string,
  toRow: (row: number, cells: readonly string[]) => ImportRow,
  sample: ImportRow[],
): ImportRow[] {
  const lower = fileName.toLowerCase();
  if (lower.endsWith(".xls")) {
    throw new MockHttpError(HTTP_UNPROCESSABLE, SheetErrorCode.FileType, "Old .xls");
  }
  if (!lower.endsWith(".csv")) return sample;
  const rows = csvRows(decode(base64));
  if (rows.length < 2)
    throw new MockHttpError(HTTP_UNPROCESSABLE, SheetErrorCode.NoRows, "No rows");
  return rows.slice(1).map((cells, index) => toRow(index + 2, cells));
}

registerMock(importStudentsEndpoint, ({ body }, { token }) => {
  requireMockActor(token, [Role.Registration, Role.SuperAdmin]);
  return result(read(body.file_name, body.data_base64, studentRow, SAMPLE_STUDENTS), body.dry_run);
});

registerMock(importDriversEndpoint, ({ body }, { token }) => {
  requireMockActor(token, [Role.BusCompany]);
  return result(read(body.file_name, body.data_base64, driverRow, SAMPLE_DRIVERS), body.dry_run);
});

// The templates are made in the browser in mock mode (see mock-template.ts); these only answer.
registerMock(studentsTemplateEndpoint, (_input, { token }) => {
  requireMockActor(token, [Role.Registration, Role.SuperAdmin]);
  return "";
});
registerMock(driversTemplateEndpoint, (_input, { token }) => {
  requireMockActor(token, [Role.BusCompany]);
  return "";
});
