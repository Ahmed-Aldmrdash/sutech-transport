import { recordAudit } from "@/features/admin-system/mock-log";
import { AuditAction } from "@/features/admin-system/schema";
import { requireMockAccount } from "@/features/auth/mock-token";
import { mockChildrenOf } from "@/features/children/mock-links";
import { allCrewDelays, allReplacements } from "@/features/crew/mock-state";
import { DelayReason } from "@/features/crew/schema";
import { findMockLine, localized, toLineSummary } from "@/features/lines/mock-builders";
import { mockFleetBus, mockFleetDriver } from "@/features/lines/mock-fleet";
import { allMockLines, findStoredMockLine } from "@/features/lines/mock-lines-state";
import { allMockReturnChanges } from "@/features/lines/mock-timetable";
import { actionsOf, allSos } from "@/features/sos/mock-state";
import { SosAction } from "@/features/sos/schema";
import { bookingOnDate } from "@/features/requests/mock-riding-line";
import { SubscriptionStatus } from "@/features/subscriptions/schema";
import { registerMock } from "@/lib/api/mock/mock-server";
import { formatClockTime, formatPhone, todayInCairo } from "@/lib/format";
import { Role, isRiderRole } from "@/lib/auth/roles";
import { createAnnouncementEndpoint, listAnnouncementsEndpoint } from "./api";
import { AnnouncementKind, type Announcement } from "./schema";
import { requireMockOffice } from "@/features/auth/mock-token";
import { newMockId } from "@/features/subscriptions/mock-state";
import { MockStorage, StoredMap } from "@/lib/api/mock/stored-map";
import { LineErrorCode } from "@/features/lines/schema";
import { MockHttpError } from "@/lib/api/mock/mock-server";

const DEFAULT_PAGE_SIZE = 20;

/** Notices taken from the Fall 2026 registration letter and Ahmed's notes (2026-11-02). */
const MOCK_ANNOUNCEMENTS = [
  {
    id: "ann_delay_ln05",
    kind: AnnouncementKind.Delay,
    lineId: "ln_05",
    publishedAt: "2026-11-02T05:10:00Z",
    titleAr: "خط 5 متأخر نحو 10 دقائق",
    titleEn: "Line 5 is running about 10 minutes late",
    bodyAr: "ازدحام على الطريق الدائري. ستمر الحافلة على المحطات متأخرة نحو 10 دقائق اليوم.",
    bodyEn:
      "Heavy traffic on the Ring Road. The bus will reach each stop about 10 minutes late today.",
  },
  {
    id: "ann_delay_ln07",
    kind: AnnouncementKind.Delay,
    lineId: "ln_07",
    publishedAt: "2026-11-02T05:20:00Z",
    titleAr: "خط 7 متأخر نحو 15 دقيقة",
    titleEn: "Line 7 is running about 15 minutes late",
    bodyAr: "ازدحام على طريق السويس. ستمر الحافلة على المحطات متأخرة نحو ربع ساعة اليوم.",
    bodyEn:
      "Heavy traffic on the Suez road. The bus will reach each stop about a quarter of an hour " +
      "late today.",
  },
  {
    id: "ann_return_times",
    kind: AnnouncementKind.ServiceChange,
    publishedAt: "2026-11-02T08:00:00Z",
    titleAr: "العودة من الجامعة 4:30",
    titleEn: "Buses leave campus at 4:30 PM",
    bodyAr:
      "تغادر جميع الحافلات الجامعة الساعة 4:30 عصرًا. إذا تغيّر موعد خطك فستجده في صفحة الخط.",
    bodyEn:
      "Every bus leaves campus at 4:30 PM. If your line's time changes, you'll see it on the " +
      "line's page.",
  },
  {
    id: "ann_arrival_window",
    kind: AnnouncementKind.Official,
    publishedAt: "2026-11-01T09:00:00Z",
    titleAr: "الوصول إلى الجامعة 8:30",
    titleEn: "Buses reach campus at 8:30",
    bodyAr: "تصل جميع الخطوط إلى الجامعة صباحًا الساعة 8:30. تنتظر الحافلة في المحطة دقيقتين فقط.",
    bodyEn:
      "Every line reaches campus at 8:30 in the morning. The bus waits at each stop for two " +
      "minutes only.",
  },
  {
    id: "ann_payment_methods",
    kind: AnnouncementKind.Official,
    publishedAt: "2026-09-01T09:00:00Z",
    titleAr: "طرق الدفع المعتمدة",
    titleEn: "Accepted ways to pay",
    bodyAr:
      "يكون الدفع بالإيداع أو التحويل إلى حساب الجامعة في البنك الأهلي ورفع الإيصال هنا، أو بالبطاقة البنكية في " +
      "مكتب الحسابات A045. لا توجد أي طريقة دفع أخرى معتمدة.",
    bodyEn:
      "Pay by deposit or transfer to the university's National Bank of Egypt account and upload " +
      "the receipt here, or by Visa at the Accounting office, room A045. No other method is accepted.",
  },
  {
    id: "ann_external_companies",
    kind: AnnouncementKind.Official,
    publishedAt: "2026-08-25T09:00:00Z",
    titleAr: "تحذير من شركات النقل الخارجية",
    titleEn: "Warning about outside transport companies",
    bodyAr:
      "لا تربط الجامعة أي علاقة بأي شركة نقل تدّعي تبعيتها لها. تعامل مع إدارة النقل بالجامعة فقط.",
    bodyEn:
      "The university has no link to any transport company claiming to work on its behalf. " +
      "Deal only with the university's Transportation office.",
  },
] as const;

function lineOf(item: (typeof MOCK_ANNOUNCEMENTS)[number], language: string) {
  const source = "lineId" in item ? findStoredMockLine(item.lineId) : undefined;
  return source ? toLineSummary(source, language) : null;
}

const DELAY_REASON_TEXT: Record<DelayReason, { ar: string; en: string }> = {
  [DelayReason.Traffic]: { ar: "ازدحام على الطريق", en: "Heavy traffic on the road" },
  [DelayReason.Breakdown]: { ar: "عطل بسيط في الحافلة", en: "A minor problem with the bus" },
  [DelayReason.Weather]: { ar: "الطقس", en: "The weather" },
  [DelayReason.RoadClosed]: { ar: "طريق مغلق", en: "A closed road" },
  [DelayReason.Other]: { ar: "ظرف على الطريق", en: "Something on the way" },
};

/** What the server posts when a driver reports a delay (POST /trips/{id}/delay). */
function crewDelayAnnouncements(language: string): Announcement[] {
  return allCrewDelays().flatMap(({ lineId, delay }) => {
    const line = findMockLine(lineId);
    if (!line) return [];
    const reason = DELAY_REASON_TEXT[delay.reason];
    const minutes = String(delay.minutes);
    return [
      {
        announcement_id: `ann_${delay.delayId}`,
        kind: AnnouncementKind.Delay,
        title: localized(
          language,
          `خط ${line.code} متأخر نحو ${minutes} دقيقة`,
          `Line ${line.code} is running about ${minutes} minutes late`,
        ),
        body: localized(
          language,
          `${reason.ar}. ستمر الحافلة على المحطات متأخرة نحو ${minutes} دقيقة.${delay.note ? ` ${delay.note}` : ""}`,
          `${reason.en}. The bus will reach each stop about ${minutes} minutes late.${delay.note ? ` ${delay.note}` : ""}`,
        ),
        line: toLineSummary(line, language),
        published_at: new Date(delay.reportedAt).toISOString(),
      },
    ];
  });
}

/**
 * What the server tells a line's riders (and, for a bus or driver change, their guardians)
 * during an emergency: calm words with no medical details (agreement, "Emergencies (SOS)").
 * Guardians never get the SOS notices themselves, raised or closed.
 */
function emergencyAnnouncements(language: string, withSos: boolean): Announcement[] {
  const notices: Announcement[] = [];
  const notice = (id: string, lineId: string, at: number, title: string, body: string) => {
    const line = findMockLine(lineId);
    if (!line) return;
    notices.push({
      announcement_id: id,
      kind: AnnouncementKind.ServiceChange,
      title,
      body,
      line: toLineSummary(line, language),
      published_at: new Date(at).toISOString(),
    });
  };
  for (const sos of withSos ? allSos() : []) {
    const code = findMockLine(sos.lineId)?.code ?? "";
    notice(
      `ann_${sos.id}`,
      sos.lineId,
      sos.createdAt,
      localized(language, `حافلة خط ${code} متوقفة على الطريق`, `Line ${code}'s bus has stopped`),
      localized(
        language,
        "تتابع إدارة النقل الحافلة الآن، وسنبلغكم بأي مستجدات.",
        "The Transportation office is following up with the bus now and will update you.",
      ),
    );
    const closed = actionsOf(sos).find((entry) => entry.action === SosAction.Close);
    if (closed) {
      notice(
        `ann_${sos.id}_closed`,
        sos.lineId,
        closed.at,
        localized(language, `حافلة خط ${code}: حُل الموقف`, `Line ${code}'s bus: all sorted`),
        localized(
          language,
          "حلّت إدارة النقل الموقف. شكرًا لصبركم.",
          "The Transportation office has handled it. Thank you for your patience.",
        ),
      );
    }
  }
  for (const { lineId, replacement } of allReplacements()) {
    const code = findMockLine(lineId)?.code ?? "";
    const bus = mockFleetBus(replacement.busId);
    const driver = mockFleetDriver(replacement.driverId);
    if (!bus || !driver) continue;
    const name = localized(language, driver.nameAr, driver.nameEn);
    notice(
      `ann_${replacement.replacementId}`,
      lineId,
      replacement.at,
      localized(language, `تغيير في حافلة خط ${code} اليوم`, `Line ${code} has a change today`),
      localized(
        language,
        `الحافلة الآن ${bus.plate} والسائق ${name} (${formatPhone(driver.phone)}).`,
        `The bus is now ${bus.plate} with driver ${name} (${formatPhone(driver.phone)}).`,
      ),
    );
  }
  return notices;
}

/**
 * What the server posts when the office changes when buses leave campus (PUT
 * /admin/timetable/return-time): a service change for each line, so its students and their
 * guardians get a notification. A change for every line at once is one notice for everyone.
 */
function returnTimeAnnouncements(language: string): Announcement[] {
  const byMoment = new Map<number, { lineId: string; time: string }[]>();
  for (const { lineId, change } of allMockReturnChanges()) {
    byMoment.set(change.at, [...(byMoment.get(change.at) ?? []), { lineId, time: change.time }]);
  }
  return [...byMoment.entries()].flatMap(([at, lines]): Announcement[] => {
    const published_at = new Date(at).toISOString();
    const clock = (time: string) =>
      localized(language, formatClockTime(time, "ar"), formatClockTime(time, "en"));
    const first = lines[0];
    if (first && lines.length === allMockLines().length) {
      return [
        {
          announcement_id: `ann_return_all_${at}`,
          kind: AnnouncementKind.ServiceChange,
          title: localized(
            language,
            `تغيّر موعد العودة: ستغادر الحافلات الجامعة الساعة ${clock(first.time)}`,
            `New return time: buses leave campus at ${clock(first.time)}`,
          ),
          body: localized(
            language,
            "الموعد الجديد لجميع الخطوط. كن في الحافلة قبل الموعد بخمس دقائق.",
            "The new time is for every line. Be on the bus five minutes before it.",
          ),
          line: null,
          published_at,
        },
      ];
    }
    return lines.flatMap(({ lineId, time }): Announcement[] => {
      const line = findMockLine(lineId);
      if (!line) return [];
      return [
        {
          announcement_id: `ann_return_${lineId}_${at}`,
          kind: AnnouncementKind.ServiceChange,
          title: localized(
            language,
            `سيغادر خط ${line.code} الجامعة الساعة ${clock(time)}`,
            `Line ${line.code} now leaves campus at ${clock(time)}`,
          ),
          body: localized(
            language,
            "هذا هو موعد العودة الجديد. كن في الحافلة قبل الموعد بخمس دقائق.",
            "This is the new return time. Be on the bus five minutes before it.",
          ),
          line: toLineSummary(line, language),
          published_at,
        },
      ];
    });
  });
}

interface MockOfficeAnnouncement {
  id: string;
  kind: typeof AnnouncementKind.Official | typeof AnnouncementKind.ServiceChange;
  lineId: string | null;
  titleAr: string;
  titleEn: string;
  bodyAr: string;
  bodyEn: string;
  publishedAt: number;
}

/** What the Transportation office posted from its announcements page. */
const officeAnnouncements = new StoredMap<MockOfficeAnnouncement>(
  "sut.mock.announcements",
  MockStorage.Local,
);

function postedByOffice(language: string): Announcement[] {
  return [...officeAnnouncements.values()].map((item) => {
    const line = item.lineId ? findStoredMockLine(item.lineId) : undefined;
    return {
      announcement_id: item.id,
      kind: item.kind,
      title: localized(language, item.titleAr, item.titleEn),
      body: localized(language, item.bodyAr, item.bodyEn),
      line: line ? toLineSummary(line, language) : null,
      published_at: new Date(item.publishedAt).toISOString(),
    };
  });
}

/** Test helper. */
export function resetOfficeAnnouncementsMock(): void {
  officeAnnouncements.clear();
}

/** Every announcement, newest first. Also read by the notifications mock. */
function mockAnnouncements(language: string, withSos: boolean): Announcement[] {
  const fixed = MOCK_ANNOUNCEMENTS.map((item) => ({
    announcement_id: item.id,
    kind: item.kind,
    title: localized(language, item.titleAr, item.titleEn),
    body: localized(language, item.bodyAr, item.bodyEn),
    line: lineOf(item, language),
    published_at: item.publishedAt,
  }));
  return [
    ...postedByOffice(language),
    ...crewDelayAnnouncements(language),
    ...emergencyAnnouncements(language, withSos),
    ...returnTimeAnnouncements(language),
    ...fixed,
  ].sort((a, b) => b.published_at.localeCompare(a.published_at));
}

/** Statuses where the student holds a seat on a line, so that line's news is theirs. */
const SEAT_STATUSES: readonly SubscriptionStatus[] = [
  SubscriptionStatus.Reserved,
  SubscriptionStatus.PaymentReview,
  SubscriptionStatus.Active,
];

/**
 * What one account may see: a student gets notices for everyone plus their own line's news,
 * never another line's. Office staff see every line.
 */
export function mockAnnouncementsFor(
  user: { id: string; role: Role },
  language: string,
): Announcement[] {
  const all = mockAnnouncements(language, user.role !== Role.Parent);
  const lineOf = (studentId: string) => {
    const booking = bookingOnDate(studentId, todayInCairo());
    return booking && SEAT_STATUSES.includes(booking.status) ? booking.lineId : null;
  };
  // Riders see their own line's news; guardians their children's lines only.
  let ownLines: (string | null)[];
  if (isRiderRole(user.role)) ownLines = [lineOf(user.id)];
  else if (user.role === Role.Parent) {
    ownLines = mockChildrenOf(user.id).map((child) => lineOf(child.user.id));
  } else return all;
  return all.filter((item) => item.line === null || ownLines.includes(item.line.line_id));
}

registerMock(listAnnouncementsEndpoint, ({ query }, { token, language }) => {
  const { user } = requireMockAccount(token);
  const page = query.page ?? 1;
  const pageSize = query.page_size ?? DEFAULT_PAGE_SIZE;
  const items = mockAnnouncementsFor(user, language).filter(
    (item) => !query.kind || item.kind === query.kind,
  );
  return { items: items.slice((page - 1) * pageSize, page * pageSize), total: items.length };
});

registerMock(createAnnouncementEndpoint, ({ body }, { token, language }) => {
  const officer = requireMockOffice(token, [Role.Transport]);
  if (body.line_id !== null && !findMockLine(body.line_id)) {
    throw new MockHttpError(404, LineErrorCode.LineNotFound, "No such line.");
  }
  const item: MockOfficeAnnouncement = {
    id: newMockId("ann"),
    kind: body.kind,
    lineId: body.line_id,
    titleAr: body.title_ar.trim(),
    titleEn: body.title_en.trim(),
    bodyAr: body.body_ar.trim(),
    bodyEn: body.body_en.trim(),
    publishedAt: Date.now(),
  };
  officeAnnouncements.set(item.id, item);
  recordAudit(officer, AuditAction.AnnouncementPosted, { ar: item.titleAr, en: item.titleEn });
  const created = postedByOffice(language).find((entry) => entry.announcement_id === item.id);
  if (!created) throw new Error("unreachable");
  return created;
});
