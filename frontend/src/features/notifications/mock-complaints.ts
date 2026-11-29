import { firstNameOf } from "@/features/auth/user-text";
import { mockChildrenOf } from "@/features/children/mock-links";
import { localized } from "@/features/lines/mock-builders";
import { COMPLAINT_TITLE } from "@/features/request-desk/mock";
import { currentRequestsOf } from "@/features/requests/mock";
import { ForwardTarget, RequestKind } from "@/features/requests/schema";
import { NotificationKind, NotificationTarget, type AppNotification } from "./schema";

/**
 * Mock only: what a guardian hears about their children's complaints (meeting 2026-11-22). A
 * complaint is not a violation and stays between the student and the offices, unless the
 * Transportation office forwards it to the guardian or takes an action because of it. Even
 * then the guardian gets the category and the office's note, never the student's own words.
 */

type Draft = Omit<AppNotification, "read_at">;

export function guardianComplaintNotifications(guardianId: string, language: string): Draft[] {
  return mockChildrenOf(guardianId).flatMap(({ user }) => {
    const name = localized(
      language,
      firstNameOf(user.name_ar ?? user.name),
      firstNameOf(user.name),
    );
    const link = { target: NotificationTarget.ChildDay, id: user.id };
    return currentRequestsOf(user.id).flatMap((request): Draft[] => {
      const { payload, office } = request;
      if (payload.kind !== RequestKind.Complaint || !office) return [];
      const title = COMPLAINT_TITLE[payload.category];
      const about = title ? localized(language, title.ar, title.en) : payload.category;
      const drafts: Draft[] = [];
      const toGuardian = office.forwards?.find((forward) => forward.to === ForwardTarget.Guardian);
      if (toGuardian) {
        drafts.push({
          notification_id: `ntf_cmp_fwd_${request.requestId}_${guardianId}`,
          kind: NotificationKind.ComplaintForwarded,
          title: localized(
            language,
            `مكتب النقل بيبلّغك بشكوى من ${name} (${about})`,
            `The Transportation office is telling you about ${name}'s complaint (${about})`,
          ),
          body: toGuardian.note,
          created_at: new Date(toGuardian.at).toISOString(),
          link,
        });
      }
      if (office.actionTaken && office.decidedAt !== null && office.note) {
        drafts.push({
          notification_id: `ntf_cmp_act_${request.requestId}_${guardianId}`,
          kind: NotificationKind.ComplaintAction,
          title: localized(
            language,
            `مكتب النقل اتخذ إجراء بخصوص ${name} (${about})`,
            `The Transportation office took action about ${name} (${about})`,
          ),
          body: localized(language, office.note.ar, office.note.en),
          created_at: new Date(office.decidedAt).toISOString(),
          link,
        });
      }
      return drafts;
    });
  });
}
