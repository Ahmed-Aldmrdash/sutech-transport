import { z } from "zod";
import { appConfig } from "@/lib/config";

/**
 * A link to an uploaded file (receipt, document, photo). The server may send a full URL
 * (`https://files.example/...`, a signed storage link) or a path on the API itself
 * (`/api/v1/files/...`). A path is turned into a full URL on the API server, so the page can
 * open it directly.
 */
export function fileUrl() {
  return z
    .string()
    .refine((value) => isFileLink(value) || isServerPath(value), {
      message: "Expected a URL or a path on the API server",
    })
    .overwrite(toAbsolute);
}

/** blob: and data: are the mock server's in-browser files. */
const FILE_PROTOCOLS = new Set(["https:", "http:", "blob:", "data:"]);

function isFileLink(value: string): boolean {
  try {
    return FILE_PROTOCOLS.has(new URL(value).protocol);
  } catch {
    return false;
  }
}

function isServerPath(value: string): boolean {
  return value.startsWith("/") && !value.startsWith("//");
}

/** Runs after the check, even when it failed: anything that isn't a server path is kept. */
function toAbsolute(value: string): string {
  if (!isServerPath(value)) return value;
  return new URL(value, appConfig.apiBaseUrl).toString();
}
