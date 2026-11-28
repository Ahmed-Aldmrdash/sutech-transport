import { mockChildrenOf } from "@/features/children/mock-links";
import { localized } from "@/features/lines/mock-builders";
import { lineMovesOf } from "@/features/lines/mock-lines-state";
import { firstNameOf } from "@/features/auth/user-text";
import { NotificationKind, NotificationTarget, type AppNotification } from "./schema";

type Draft = Omit<AppNotification, "read_at">;

/** To a rider whose line the office merged into another: the new line, stop and time. */
export function lineMoveNotifications(userId: string, language: string): Draft[] {
  return lineMovesOf(userId).map((move) => ({
    notification_id: `ntf_move_${move.moveId}`,
    kind: NotificationKind.LineChanged,
    title: localized(language, `خطك بقى خط ${move.toCode}`, `Your line is now line ${move.toCode}`),
    body: localized(
      language,
      `خط ${move.fromCode} اتدمج في خط ${move.toCode} (${move.toName.ar}). محطتك: ${move.stopName.ar}، الساعة ${move.pickupTime}.`,
      `Line ${move.fromCode} was merged into line ${move.toCode} (${move.toName.en}). Your stop: ${move.stopName.en}, at ${move.pickupTime}.`,
    ),
    created_at: new Date(move.at).toISOString(),
    link: { target: NotificationTarget.Home, id: null },
  }));
}

/** The same news to each guardian of a moved student. */
export function guardianLineMoveNotifications(guardianId: string, language: string): Draft[] {
  return mockChildrenOf(guardianId).flatMap((child) => {
    const name = firstNameOf(
      localized(language, child.user.name_ar ?? child.user.name, child.user.name),
    );
    return lineMovesOf(child.user.id).map((move) => ({
      notification_id: `ntf_move_${move.moveId}_${guardianId}`,
      kind: NotificationKind.LineChanged,
      title: localized(
        language,
        `خط ${name} بقى خط ${move.toCode}`,
        `${name}'s line is now line ${move.toCode}`,
      ),
      body: localized(
        language,
        `خط ${move.fromCode} اتدمج في خط ${move.toCode} (${move.toName.ar}). المحطة: ${move.stopName.ar}، الساعة ${move.pickupTime}.`,
        `Line ${move.fromCode} was merged into line ${move.toCode} (${move.toName.en}). Stop: ${move.stopName.en}, at ${move.pickupTime}.`,
      ),
      created_at: new Date(move.at).toISOString(),
      link: { target: NotificationTarget.ChildDay, id: child.user.id },
    }));
  });
}
