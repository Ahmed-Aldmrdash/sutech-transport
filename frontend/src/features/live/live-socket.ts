import { isMockMode, appConfig } from "@/lib/config";
import { getLiveTicket } from "./api";
import { LiveEvent, liveMessageSchema } from "./schema";

/** Fired on window when the server says something new is waiting (pages may refresh). */
const LIVE_NOTIFICATION_EVENT = "suway:notification";

interface LiveNotification {
  kind?: string;
  title?: string;
  body?: string;
  target?: string | null;
}

const FIRST_RETRY_MS = 2_000;
const MAX_RETRY_MS = 60_000;

/**
 * Keeps one WebSocket to the API open while the app is signed in, and calls `onNotification`
 * for each new notification. It signs in with a one-minute ticket (the session cookie can't
 * travel to the API host), reconnects with a growing pause, and stays off in mock mode or
 * without NEXT_PUBLIC_WS_URL: the pages then keep checking every minute. Returns a stop
 * function.
 */
export function startLiveSocket(onNotification: (item: LiveNotification) => void): () => void {
  const url = appConfig.wsUrl;
  if (isMockMode || !url || typeof WebSocket === "undefined") return () => undefined;
  const base: string = url;
  let socket: WebSocket | null = null;
  let timer: number | undefined;
  let retry = FIRST_RETRY_MS;
  let stopped = false;

  const schedule = () => {
    if (stopped) return;
    timer = window.setTimeout(() => void open(), retry);
    retry = Math.min(retry * 2, MAX_RETRY_MS);
  };

  async function open() {
    if (stopped) return;
    let ticket: string;
    try {
      ticket = (await getLiveTicket()).ticket;
    } catch {
      schedule();
      return;
    }
    if (stopped) return;
    const joiner = base.includes("?") ? "&" : "?";
    const next = new WebSocket(`${base}${joiner}ticket=${encodeURIComponent(ticket)}`);
    socket = next;
    next.onopen = () => {
      retry = FIRST_RETRY_MS;
    };
    next.onmessage = (message) => {
      let parsed: unknown;
      try {
        parsed = JSON.parse(String(message.data));
      } catch {
        return;
      }
      const result = liveMessageSchema.safeParse(parsed);
      if (!result.success || result.data.event !== LiveEvent.NotificationNew) return;
      const item = (result.data.data ?? {}) as LiveNotification;
      onNotification(item);
      window.dispatchEvent(new CustomEvent(LIVE_NOTIFICATION_EVENT, { detail: item }));
    };
    next.onclose = () => {
      if (socket === next) socket = null;
      schedule();
    };
  }

  void open();
  return () => {
    stopped = true;
    window.clearTimeout(timer);
    socket?.close();
  };
}
