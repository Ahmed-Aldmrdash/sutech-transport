import { eventsWithRegistration } from "@/features/event-buses/registration-state";
import { localized } from "@/features/lines/mock-builders";
import { EventStatus } from "@/features/event-buses/schema";
import { NotificationKind, NotificationTarget, type AppNotification } from "./schema";

/**
 * Mock only: what students hear about event buses (meeting 2026-11-22). Every student is told
 * when the Transportation office opens registration for an event, and the students registered
 * for it are told when the event is cancelled.
 */

type Draft = Omit<AppNotification, "read_at">;

const link = { target: NotificationTarget.Events, id: null };

export function studentEventNotifications(studentId: string, language: string): Draft[] {
  return eventsWithRegistration().flatMap(({ event, registration }): Draft[] => {
    const title = localized(language, event.title.ar, event.title.en);
    const drafts: Draft[] = [
      {
        notification_id: `ntf_evt_open_${event.eventId}`,
        kind: NotificationKind.EventRegistration,
        title: localized(
          language,
          `التسجيل مفتوح لحافلات ${title}`,
          `Registration is open for the ${title} buses`,
        ),
        body: localized(
          language,
          `يوم ${event.eventDate}، تتحرك الحافلة ${event.departsAt}. سجّل من صفحة الفعاليات.`,
          `On ${event.eventDate}, the bus leaves at ${event.departsAt}. Register on the events page.`,
        ),
        created_at: new Date(registration.openedAt).toISOString(),
        link,
      },
    ];
    const registered = registration.registrants.some((item) => item.studentId === studentId);
    if (event.status === EventStatus.Cancelled && event.cancellation && registered) {
      drafts.push({
        notification_id: `ntf_evt_cancel_${event.eventId}_${studentId}`,
        kind: NotificationKind.EventRegistration,
        title: localized(language, `أُلغيت ${title}`, `${title} was cancelled`),
        body: localized(language, event.cancellation.reason.ar, event.cancellation.reason.en),
        created_at: new Date(event.cancellation.at).toISOString(),
        link: null,
      });
    }
    return drafts;
  });
}
