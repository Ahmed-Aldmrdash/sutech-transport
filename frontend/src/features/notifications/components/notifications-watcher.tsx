"use client";

import { useEffect } from "react";
import { Tone } from "@/components/ui/tone";
import { useToast } from "@/components/ui/toast";
import { startLiveSocket } from "@/features/live/live-socket";
import { listNotifications } from "../api";
import { unreadStore } from "../unread-store";

/** How often the badge checks for news when the live connection is not there. */
const POLL_MS = 60_000;

/**
 * Keeps the unread badge current: on mount, every minute, when the app comes back, and at once
 * when the live connection says a notification arrived (shown as a short message too).
 */
export function NotificationsWatcher() {
  const toast = useToast();
  useEffect(() => {
    let controller = new AbortController();
    const check = () => {
      controller.abort();
      controller = new AbortController();
      listNotifications({ page_size: 1 }, { signal: controller.signal }).then(
        (page) => unreadStore.set(page.unread_count),
        () => undefined, // The badge just keeps its last value; the page shows errors.
      );
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") check();
    };
    check();
    const timer = window.setInterval(check, POLL_MS);
    document.addEventListener("visibilitychange", onVisible);
    const stopLive = startLiveSocket((item) => {
      check();
      if (item.title) toast.show({ title: item.title, description: item.body, tone: Tone.Info });
    });
    return () => {
      stopLive();
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [toast]);
  return null;
}
