import { z } from "zod";

/** What happens to a row of the sheet when it is imported. */
export const ImportAction = {
  Create: "create",
  Update: "update",
  Unchanged: "unchanged",
  Error: "error",
} as const;
export type ImportAction = (typeof ImportAction)[keyof typeof ImportAction];

/** Why the server could not read the file at all (422). */
export const SheetErrorCode = {
  Unreadable: "FILE_UNREADABLE",
  Empty: "FILE_EMPTY",
  TooLarge: "FILE_TOO_LARGE",
  FileType: "FILE_TYPE",
  HeaderNotFound: "HEADER_NOT_FOUND",
  NoRows: "NO_ROWS",
  TooManyRows: "TOO_MANY_ROWS",
} as const;
export type SheetErrorCode = (typeof SheetErrorCode)[keyof typeof SheetErrorCode];

/** The file as it is sent: base64 in JSON, like the receipts. */
export const sheetUploadBodySchema = z.object({
  file_name: z.string().min(1).max(255),
  content_type: z.string().max(120),
  data_base64: z.string().min(4),
  /** true: check every row and say what would happen, write nothing. */
  dry_run: z.boolean(),
});
export type SheetUploadBody = z.infer<typeof sheetUploadBodySchema>;

export const importRowSchema = z.object({
  /** The row number as the person sees it in Excel. */
  row: z.number().int(),
  /** The student's university ID, or the driver's licence number (or phone). */
  key: z.string(),
  name: z.string(),
  action: z.enum(ImportAction),
  /** Codes, e.g. PHONE_INVALID; the screen translates them. */
  errors: z.array(z.string()),
  /** The fields that change on an existing record, plus guardian_created / guardian_linked. */
  changes: z.array(z.string()),
});
export type ImportRow = z.infer<typeof importRowSchema>;

export const importResultSchema = z.object({
  dry_run: z.boolean(),
  summary: z.object({
    total: z.number().int(),
    create: z.number().int(),
    update: z.number().int(),
    unchanged: z.number().int(),
    error: z.number().int(),
  }),
  rows: z.array(importRowSchema),
  guardians_created: z.number().int(),
});
export type ImportResult = z.infer<typeof importResultSchema>;

/** The file download endpoints answer with the .xlsx itself; this only documents it. */
export const templateFileSchema = z.string().describe("The .xlsx template file");

/** Sheets over this size are refused before they are sent (the server refuses them too). */
export const MAX_SHEET_BYTES = 5 * 1024 * 1024;
export const SHEET_ACCEPT = ".xlsx,.csv";
