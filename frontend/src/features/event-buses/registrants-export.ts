import type { Registrant } from "./registration-schema";

/** The column titles in the reader's language. */
interface RegistrantSheetText {
  sheet: string;
  name: string;
  identifier: string;
  faculty: string;
  level: string;
  phone: string;
  note: string;
  registeredAt: string;
}

/** "sutech_event_open-day-2026_2026-12-07.xlsx" */
export function registrantsFileName(title: string, eventDate: string): string {
  const slug = title
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-+|-+$/g, "");
  return `sutech_event_${slug || "event"}_${eventDate}.xlsx`;
}

/**
 * The registered students as an Excel sheet, made in the browser from the list on screen (in
 * both modes: the server sends the list, not a file). Loaded only when the office downloads it.
 */
async function registrantsWorkbook(
  rows: readonly Registrant[],
  text: RegistrantSheetText,
  formatTime: (iso: string) => string,
  rightToLeft: boolean,
): Promise<Blob> {
  const { default: writeXlsxFile } = await import("write-excel-file/browser");
  const header = [
    text.name,
    text.identifier,
    text.faculty,
    text.level,
    text.phone,
    text.note,
    text.registeredAt,
  ].map((value) => ({ value, fontWeight: "bold" as const }));
  const body = rows.map((row) => [
    { value: row.name, type: String },
    { value: row.identifier, type: String },
    row.faculty ? { value: row.faculty, type: String } : null,
    row.level === null ? null : { value: row.level, type: Number },
    { value: row.phone, type: String },
    row.note ? { value: row.note, type: String } : null,
    { value: formatTime(row.registered_at), type: String },
  ]);
  return writeXlsxFile([header, ...body], {
    sheet: text.sheet.slice(0, 31),
    rightToLeft,
    stickyRowsCount: 1,
  }).toBlob();
}

function saveFile(blob: Blob, fileName: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName;
  document.body.append(link);
  link.click();
  link.remove();
  // Give the browser a moment to start the download before the URL goes away.
  setTimeout(() => URL.revokeObjectURL(url), 1_000);
}

/** Makes the sheet and hands it to the browser as a download. */
export async function downloadRegistrants(
  fileName: string,
  ...sheet: Parameters<typeof registrantsWorkbook>
): Promise<void> {
  saveFile(await registrantsWorkbook(...sheet), fileName);
}
