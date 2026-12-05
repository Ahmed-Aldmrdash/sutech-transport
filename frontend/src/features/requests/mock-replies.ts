import { localized } from "@/features/lines/mock-builders";
import { findStoredMockLine } from "@/features/lines/mock-lines-state";
import { formatCalendarDate, formatClockTime, formatMoney } from "@/lib/format";
import type { MockRequestPayload, MockText } from "./mock-state";
import { ComplaintCategory, RequestKind } from "./schema";

/**
 * Ready-made answers the office can send as they are or edit (the request desk fills the note
 * box with them). The real server can keep its own templates; the office always has the last
 * word on what the student reads.
 */

const TRANSPORT_ROOM = "A039";
const PAYOUT_DAYS = 45;
const PROCESSING_DAYS = 3;

interface MockReplies {
  open: MockText | null;
  approve: MockText | null;
  reject: MockText | null;
  resolve: MockText | null;
}

const NONE: MockReplies = { open: null, approve: null, reject: null, resolve: null };

/** "From Nov 8 to Nov 22" for a temporary change, "From Nov 8" for a permanent one, in words. */
function changePeriod(startsOn: string, endsOn: string | null): MockText {
  const from = { ar: formatCalendarDate(startsOn, "ar"), en: formatCalendarDate(startsOn, "en") };
  if (!endsOn) return { ar: `من يوم ${from.ar}`, en: `From ${from.en}` };
  const to = { ar: formatCalendarDate(endsOn, "ar"), en: formatCalendarDate(endsOn, "en") };
  return { ar: `من يوم ${from.ar} حتى يوم ${to.ar}`, en: `From ${from.en} to ${to.en}` };
}

const COMPLAINT_REPLY: Record<ComplaintCategory, MockText> = {
  [ComplaintCategory.DriverBehaviour]: {
    ar: "تواصلنا مع السائق وشركة أبو الهول، ووُجّه إليه تنبيه. إذا تكرر ذلك فأبلغنا فورًا.",
    en: "We spoke to the driver and Abu El Hol, and he has been warned. Tell us at once if it happens again.",
  },
  [ComplaintCategory.Delay]: {
    ar: "راجعنا مواعيد الخط مع الشركة، وسنتابع مواعيد الوصول في الأيام القادمة.",
    en: "We reviewed the line's timings with the bus company and will watch arrivals over the next days.",
  },
  [ComplaintCategory.BusCondition]: {
    ar: "أبلغنا الشركة، وستُراجَع الحافلة (التكييف والنظافة والمقاعد) قبل الأسبوع القادم.",
    en: "We told the bus company; the bus (air conditioning, cleaning, seats) will be checked before next week.",
  },
  [ComplaintCategory.Crowding]: {
    ar: "راجعنا عدد المشتركين على الخط، ولكل طالب مقعد. سيتحقق المشرف من البطاقات عند الركوب.",
    en: "We checked the line's subscribers: every student has a seat. The supervisor will check cards when boarding.",
  },
  [ComplaintCategory.Safety]: {
    ar: "شكرًا لإبلاغك. أُجري تحقيق مع الشركة، وإذا كان هناك خطر الآن فاستخدم زر الطوارئ.",
    en: "Thank you for reporting it. We opened an investigation with the bus company. If you are in danger now, use the emergency button.",
  },
  [ComplaintCategory.Payment]: {
    ar: "راجعت الإدارة المالية الإيصال. إذا استمرت المشكلة، فراجع مكتب الحسابات A045 ومعك أصل الإيصال.",
    en: "We checked your receipt in Finance. If there is still a problem, visit the Accounting office, A045, with the original receipt.",
  },
  [ComplaintCategory.Other]: {
    ar: "شكرًا لملاحظتك، سُجّلت ونحن نتابعها.",
    en: "Thank you, your note is recorded and we are following it up.",
  },
};

/** The refund the office approves, in words, for the student. */
export function refundApprovedReply(piasters: number): MockText {
  return {
    ar:
      `تمت الموافقة على استرداد ${formatMoney(piasters, "ar")}. سيكون الشيك باسم ولي ` +
      `الأمر خلال ${PAYOUT_DAYS} يومًا، وسنبلغك فور جاهزيته. أُلغي الاشتراك.`,
    en:
      `A refund of ${formatMoney(piasters, "en")} is approved. The cheque will be in your ` +
      `guardian's name within ${PAYOUT_DAYS} days; we'll tell you when it's ready. The ` +
      `subscription is cancelled.`,
  };
}

export function suggestedReplies(payload: MockRequestPayload): MockReplies {
  switch (payload.kind) {
    case RequestKind.LineChange: {
      const line = findStoredMockLine(payload.toLineId);
      if (!line) return NONE;
      const [, stopAr = "", stopEn = ""] = line.stops[payload.toStopOrder - 1] ?? [];
      const period = changePeriod(payload.startsOn, payload.endsOn);
      return {
        open: {
          ar: "استلمنا الاستمارة بعد موافقة ولي الأمر، ونراجع المقاعد المتاحة على الخط.",
          en: "We got your form with your guardian's approval and are checking seats on the line.",
        },
        approve: {
          ar:
            `تمت الموافقة. ${period.ar} اركب خط ${line.code} (${localized("ar", line.nameAr, line.nameEn)}) ` +
            `من محطة ${stopAr}، واعرض البطاقة على المشرف كالمعتاد.`,
          en:
            `Approved. ${period.en}, ride line ${line.code} (${line.nameEn}) from ${stopEn}, and ` +
            `show your card to the supervisor as usual.`,
        },
        reject: {
          ar:
            `نأسف، خط ${line.code} مكتمل الآن ولا يوجد مقعد شاغر. جرّب خطًا به مقاعد شاغرة، أو ` +
            `راجعنا في مكتب ${TRANSPORT_ROOM}.`,
          en:
            `Sorry, line ${line.code} is full and has no free seat now. Try a line with free ` +
            `seats, or see us at office ${TRANSPORT_ROOM}.`,
        },
        resolve: null,
      };
    }
    case RequestKind.Refund:
      return {
        open: {
          ar:
            payload.estimatedRefundPiasters === null
              ? `أرسلنا المستندات إلى إدارة الجامعة للبت فيها. أحضر أصل إيصال الدفع إلى مكتب النقل ` +
                `${TRANSPORT_ROOM}. يستغرق القرار نحو ${PROCESSING_DAYS} أيام عمل.`
              : `أحضر أصل إيصال الدفع إلى مكتب النقل ${TRANSPORT_ROOM}.`,
          en:
            payload.estimatedRefundPiasters === null
              ? `We sent your documents to the university administration to decide. Bring the ` +
                `original payment receipt to the Transportation office, ${TRANSPORT_ROOM}. A ` +
                `decision takes about ${PROCESSING_DAYS} working days.`
              : `Bring the original payment receipt to the Transportation office, ${TRANSPORT_ROOM}.`,
        },
        approve:
          payload.estimatedRefundPiasters === null
            ? null
            : refundApprovedReply(payload.estimatedRefundPiasters),
        reject: {
          ar: "نأسف، لا تنطبق سياسة الاسترداد على هذا الطلب. إذا كانت لديك مستندات أخرى فتواصل معنا.",
          en: "Sorry, this request doesn't meet the refund policy. Talk to us if you have other documents.",
        },
        resolve: null,
      };
    case RequestKind.Complaint:
      return { ...NONE, resolve: COMPLAINT_REPLY[payload.category] };
    case RequestKind.ModelPermit:
      return {
        open: {
          ar:
            `استلمنا التصريح، ونراجعه مع ${payload.supervisorName}. وسترد عليك إدارة السلامة والصحة ` +
            `المهنية (HSE).`,
          en:
            `We got your permit and are checking it with ${payload.supervisorName}. HSE will ` +
            `answer you.`,
        },
        approve: {
          ar:
            `وافقت إدارة السلامة والصحة المهنية (HSE). يوم ${formatCalendarDate(payload.entryDate, "ar")} الساعة ` +
            `${formatClockTime(payload.entryTime, "ar")} اعرض هذا التصريح على السائق والمشرف قبل ` +
            `الركوب، وأبقِ المجسم بعيدًا عن الممر.`,
          en:
            `HSE approved it. On ${formatCalendarDate(payload.entryDate, "en")} ` +
            `at ${formatClockTime(payload.entryTime, "en")}, show this permit to the driver and ` +
            `supervisor before you board, and keep the model out of the aisle.`,
        },
        reject: {
          ar: "لم توافق إدارة السلامة والصحة المهنية (HSE) على إدخال هذا المجسم إلى الحافلة. تواصل معنا إذا كنت بحاجة إلى حل آخر.",
          en: "HSE did not approve this model on the bus. Talk to us if you need another way.",
        },
        resolve: null,
      };
  }
}
