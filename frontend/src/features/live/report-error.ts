import { isMockMode } from "@/lib/config";
import { reportClientError } from "./api";

const MAX_REPORTS_PER_PAGE = 5;
let sent = 0;

/**
 * Tells the server that a page crashed (message, page, digest, stack; never form data), so the
 * team sees it in the log and in Sentry. A few per page load at most; failures are ignored.
 */
export function reportPageError(error: Error & { digest?: string }): void {
  if (isMockMode || sent >= MAX_REPORTS_PER_PAGE || typeof window === "undefined") return;
  sent += 1;
  void reportClientError({
    message: String(error.message || error.name || "Error").slice(0, 500),
    path: window.location.pathname.slice(0, 300),
    ...(error.digest ? { digest: error.digest.slice(0, 100) } : {}),
    ...(error.stack ? { stack: error.stack.slice(0, 4000) } : {}),
    user_agent: navigator.userAgent.slice(0, 300),
  }).catch(() => undefined);
}
