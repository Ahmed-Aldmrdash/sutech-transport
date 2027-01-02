import { callEndpoint, fetchEndpointFile, type RequestOptions } from "@/lib/api/client";
import { HttpMethod, defineEndpoint } from "@/lib/api/endpoint";
import { Role } from "@/lib/auth/roles";
import { isMockMode } from "@/lib/config";
import {
  importResultSchema,
  sheetUploadBodySchema,
  templateFileSchema,
  type ImportResult,
  type SheetUploadBody,
} from "./schema";

const TAG = "imports";
const REGISTRARS = [Role.Registration, Role.SuperAdmin];
const COMPANY = [Role.BusCompany];

const ROW_RULES =
  "Send with `dry_run: true` first: every row is checked and the answer says what would happen " +
  "(create / update / unchanged / error, with error codes and the changed fields), and nothing " +
  "is written. Send again with `dry_run: false` to write the good rows; rows with errors are " +
  "skipped. Reads .xlsx or .csv (UTF-8 or Windows Arabic), up to 5 MB and 5,000 rows; the " +
  "header row may sit under a title, within the first 10 rows, in Arabic or English. " +
  "File errors (422): FILE_UNREADABLE, FILE_EMPTY, FILE_TOO_LARGE, FILE_TYPE (old .xls), " +
  "HEADER_NOT_FOUND, NO_ROWS, TOO_MANY_ROWS. Written to the audit log.";

export const importStudentsEndpoint = defineEndpoint({
  id: "imports.students",
  method: HttpMethod.Post,
  path: "/admin/imports/students",
  summary:
    "Registration uploads the students sheet: university ID (9 digits), English and Arabic " +
    "name, email, phone, faculty, level, guardian name and phone. A new ID makes a student " +
    "account (a phone is needed to sign in); a known ID updates only the filled cells. A " +
    "guardian phone makes the guardian account if there is none and links it. Row codes: " +
    "ID_INVALID, NAME_MISSING, PHONE_MISSING, PHONE_INVALID, PHONE_TAKEN, EMAIL_INVALID, " +
    "LEVEL_INVALID, GUARDIAN_PHONE_INVALID, GUARDIAN_SAME_PHONE, GUARDIAN_PHONE_TAKEN, " +
    "DUPLICATE_IN_SHEET, DUPLICATE_PHONE_IN_SHEET, ID_TAKEN_OTHER_ROLE. " +
    ROW_RULES,
  tag: TAG,
  access: REGISTRARS,
  body: sheetUploadBodySchema,
  response: importResultSchema,
});

export const studentsTemplateEndpoint = defineEndpoint({
  id: "imports.studentsTemplate",
  method: HttpMethod.Get,
  path: "/admin/imports/students/template",
  summary:
    'The students sheet to fill in (.xlsx, "SUWay-students-template.xlsx"): the headers in ' +
    "English and Arabic, one example row, cells as text so leading zeros stay, and a notes sheet.",
  tag: TAG,
  access: REGISTRARS,
  response: templateFileSchema,
});

export const importDriversEndpoint = defineEndpoint({
  id: "imports.drivers",
  method: HttpMethod.Post,
  path: "/bus-company/imports/drivers",
  summary:
    "Abu El Hol uploads its drivers sheet: Arabic and English name, phone, national ID (14 " +
    "digits), licence number and licence end date. A driver is matched by licence number, " +
    "national ID or phone; a new one joins the company's drivers. Row codes: NAME_MISSING, " +
    "PHONE_INVALID, NATIONAL_ID_INVALID, LICENSE_MISSING, DATE_INVALID, DATE_MISSING, " +
    "LICENSE_EXPIRED, DUPLICATE_IN_SHEET, MATCHES_SEVERAL_DRIVERS, DRIVER_OF_ANOTHER_COMPANY. " +
    ROW_RULES,
  tag: TAG,
  access: COMPANY,
  body: sheetUploadBodySchema,
  response: importResultSchema,
});

export const driversTemplateEndpoint = defineEndpoint({
  id: "imports.driversTemplate",
  method: HttpMethod.Get,
  path: "/bus-company/imports/drivers/template",
  summary: 'The drivers sheet to fill in (.xlsx, "SUWay-drivers-template.xlsx"), as above.',
  tag: TAG,
  access: COMPANY,
  response: templateFileSchema,
});

export const importsEndpoints = [
  importStudentsEndpoint,
  studentsTemplateEndpoint,
  importDriversEndpoint,
  driversTemplateEndpoint,
] as const;

export type SheetKind = "students" | "drivers";

const IMPORT_OF = { students: importStudentsEndpoint, drivers: importDriversEndpoint } as const;
const TEMPLATE_OF = {
  students: studentsTemplateEndpoint,
  drivers: driversTemplateEndpoint,
} as const;
const TEMPLATE_NAME: Record<SheetKind, string> = {
  students: "SUWay-students-template.xlsx",
  drivers: "SUWay-drivers-template.xlsx",
};

export function importSheet(
  kind: SheetKind,
  body: SheetUploadBody,
  options?: RequestOptions,
): Promise<ImportResult> {
  return callEndpoint(IMPORT_OF[kind], { body }, options);
}

/** Downloads the template: the server's file, or in mock mode one made in the browser. */
export async function downloadTemplate(kind: SheetKind): Promise<void> {
  const file = isMockMode
    ? await (await import("./mock-template")).buildMockTemplate(kind, TEMPLATE_NAME[kind])
    : await fetchEndpointFile(TEMPLATE_OF[kind], {}, TEMPLATE_NAME[kind]);
  const url = URL.createObjectURL(file.blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = file.fileName;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1_000);
}
