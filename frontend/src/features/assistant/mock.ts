import { requireMockStudent } from "@/features/subscriptions/mock";
import { registerMock } from "@/lib/api/mock/mock-server";
import { askAssistantEndpoint } from "./api";
import type { AssistantAnswer } from "./schema";

/**
 * Mock only: a few answers from the university's transport documents, picked by keywords.
 * The real assistant (the AI team's) searches the documents and writes the answer.
 */
interface MockFaq {
  keywords: readonly string[];
  ar: string;
  en: string;
  sources: readonly [string, string][];
}

const FAQ: readonly MockFaq[] = [
  {
    keywords: ["price", "cost", "how much", "fee", "سعر", "بكام", "تمن", "مصاريف", "فلوس"],
    ar: "اشتراك الحافلة 15,000 جنيه للفصل الدراسي، بالسعر نفسه لجميع الخطوط.",
    en: "The bus subscription is EGP 15,000 per term, the same on every line.",
    sources: [["رد الجامعة: الأسعار", "University reply: prices"]],
  },
  {
    keywords: ["pay", "bank", "visa", "receipt", "دفع", "ادفع", "بنك", "فيزا", "إيصال", "ايصال"],
    ar: "يكون الدفع بالإيداع أو التحويل إلى حساب الجامعة في البنك الأهلي ثم رفع صورة الإيصال من صفحة الدفع، أو بالبطاقة البنكية في مكتب A045. لا يُقبل الدفع عبر فوري أو إنستاباي.",
    en: "Pay by deposit or transfer to the university's NBE account and upload the receipt on the Payment page, or by Visa at office A045. There is no Fawry or InstaPay.",
    sources: [["رد الجامعة: طرق الدفع", "University reply: payment"]],
  },
  {
    keywords: ["refund", "cancel", "استرداد", "استرجاع", "الغاء", "إلغاء"],
    ar: "تُحدَّد نسبة الاسترداد حسب توقيت الطلب من بداية الفصل الدراسي، ويتطلب موافقة ولي الأمر، ويُرد المبلغ بشيك. قدّم الطلب من الطلبات ← استرداد.",
    en: "Refunds are a share of the price depending on when you ask in the term, need your guardian's approval and are paid by cheque. Apply from Requests → Refund.",
    sources: [["سياسة الاسترداد", "Refund policy"]],
  },
  {
    keywords: ["not going", "absent", "skip", "مش رايح", "مش هروح", "غياب", "غايب"],
    ar: 'من صفحة "لن أذهب اليوم" أبلغ قبل تحرك الحافلة من أول محطة. يُبلَّغ السائق ومكتب النقل، ويصل ولي أمرك إشعار فقط دون الحاجة إلى موافقته.',
    en: 'Use "Not going today" before the bus leaves the first stop. The driver and the office are told, and your guardian only gets a notification, no approval needed.',
    sources: [["قواعد الركوب", "Riding rules"]],
  },
  {
    keywords: ["change line", "line change", "move", "تغيير", "اغير", "أغير", "خط تاني"],
    ar: "يكون تغيير الخط بتقديم طلب من الطلبات ← تغيير خط. يجب أن يوافق ولي أمرك أولًا، ثم يراجعه مكتب النقل حسب توفر المقاعد.",
    en: "Ask from Requests → Line change. Your guardian approves first, then the Transportation office reviews it if there is a seat.",
    sources: [["استمارة تغيير الخط", "Line change form"]],
  },
  {
    keywords: ["card", "qr", "scan", "كارنيه", "كارت", "باركود"],
    ar: 'افتح "البطاقة" واعرضها على السائق أو المشرف عند الركوب. يتغير الرمز كل 30 ثانية، لذا لا تُقبل لقطة الشاشة.',
    en: 'Open "My card" and show it to the driver or supervisor as you board. The code changes every 30 seconds, so a screenshot won\'t work.',
    sources: [["قواعد الركوب", "Riding rules"]],
  },
  {
    keywords: [
      "return",
      "leave campus",
      "back",
      "4:30",
      "8:30",
      "time",
      "رجوع",
      "بيرجع",
      "مرواح",
      "روحة",
      "الساعة كام",
      "معاد",
      "ميعاد",
    ],
    ar: "تصل جميع الحافلات إلى الجامعة الساعة 8:30 صباحًا، وتغادرها الساعة 4:30 عصرًا.",
    en: "Every bus reaches campus at 8:30 AM and leaves campus at 4:30 PM.",
    sources: [["مواعيد الخطوط", "Routes timetable"]],
  },
  {
    keywords: ["book", "booking", "seat", "register", "حجز", "احجز", "كرسي", "تسجيل"],
    ar: 'يتم الحجز من صفحة "الخطوط والحجز" خلال الفترة التي يفتحها مكتب النقل فقط. بعد إغلاق الحجز لا يمكن لأحد الحجز حتى لو توفرت مقاعد، إلا إذا مدّدت الإدارة فترة التسجيل.',
    en: 'Book from "Lines & booking" only while the Transportation office has booking open. Once it closes nobody can book, even with free seats, unless the office extends it.',
    sources: [["فترة الحجز", "Booking window"]],
  },
  {
    keywords: ["rule", "conduct", "food", "smoke", "قواعد", "سلوك", "أكل", "تدخين", "مخالفة"],
    ar: "يُمنع الأكل والتدخين ورفع الصوت في الحافلة، ويجب الالتزام بالمحطة والموعد. تُسجَّل المخالفة وقد تؤدي إلى إنذار أو إيقاف مؤقت.",
    en: "No food, smoking or loud noise on the bus; keep to your stop and time. Violations are recorded and can lead to a warning or a suspension.",
    sources: [["لائحة السلوك في حافلات الجامعة", "Code of Conduct on University Buses"]],
  },
];

const ARABIC = /[؀-ۿ]/;

export function mockAnswer(question: string): AssistantAnswer {
  const text = question.toLowerCase();
  const arabic = ARABIC.test(question);
  const hit = FAQ.find((item) => item.keywords.some((word) => text.includes(word)));
  if (!hit) {
    return {
      answer: arabic
        ? "لم أجد إجابة مؤكدة في مستندات الجامعة. تواصل مع مكتب النقل وسيساعدك."
        : "I couldn't find a sure answer in the university's documents. The Transportation office can help.",
      sources: [],
      needs_office: true,
    };
  }
  return {
    answer: arabic ? hit.ar : hit.en,
    sources: hit.sources.map(([ar, en]) => (arabic ? ar : en)),
    needs_office: false,
  };
}

registerMock(askAssistantEndpoint, ({ body }, { token }) => {
  requireMockStudent(token);
  return mockAnswer(body.question);
});
