import { getPushPublicKey, removePushSubscription, savePushSubscription } from "./api";

export const PushState = {
  /** The browser has no Web Push (older iPhone Safari outside the home-screen app). */
  Unsupported: "unsupported",
  /** The person blocked notifications for this site in the browser. */
  Blocked: "blocked",
  Off: "off",
  On: "on",
} as const;
export type PushState = (typeof PushState)[keyof typeof PushState];

function supported(): boolean {
  return (
    typeof window !== "undefined" &&
    "serviceWorker" in navigator &&
    "PushManager" in window &&
    "Notification" in window
  );
}

/** The VAPID key as PushManager wants it. */
function keyBytes(base64url: string): Uint8Array<ArrayBuffer> {
  const padded = base64url
    .replace(/-/g, "+")
    .replace(/_/g, "/")
    .padEnd(Math.ceil(base64url.length / 4) * 4, "=");
  const raw = atob(padded);
  const bytes = new Uint8Array(new ArrayBuffer(raw.length));
  for (let index = 0; index < raw.length; index += 1) bytes[index] = raw.charCodeAt(index);
  return bytes;
}

async function registration(): Promise<ServiceWorkerRegistration | null> {
  if (!supported()) return null;
  return (await navigator.serviceWorker.getRegistration()) ?? null;
}

export async function currentPushState(): Promise<PushState> {
  if (!supported()) return PushState.Unsupported;
  if (Notification.permission === "denied") return PushState.Blocked;
  const reg = await registration();
  if (!reg) return PushState.Unsupported;
  return (await reg.pushManager.getSubscription()) ? PushState.On : PushState.Off;
}

/** Asks the browser, then tells the server where to send this person's notifications. */
export async function turnPushOn(): Promise<PushState> {
  if (!supported()) return PushState.Unsupported;
  const permission = await Notification.requestPermission();
  if (permission !== "granted") return permission === "denied" ? PushState.Blocked : PushState.Off;
  const reg = (await registration()) ?? (await navigator.serviceWorker.ready);
  const key = await getPushPublicKey();
  const subscription =
    (await reg.pushManager.getSubscription()) ??
    (await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: keyBytes(key),
    }));
  const json = subscription.toJSON();
  await savePushSubscription({
    endpoint: subscription.endpoint,
    keys: { p256dh: json.keys?.p256dh ?? "", auth: json.keys?.auth ?? "" },
    user_agent: navigator.userAgent.slice(0, 255),
  });
  return PushState.On;
}

export async function turnPushOff(): Promise<PushState> {
  const reg = await registration();
  const subscription = await reg?.pushManager.getSubscription();
  if (subscription) {
    await removePushSubscription(subscription.endpoint).catch(() => undefined);
    await subscription.unsubscribe();
  }
  return PushState.Off;
}
