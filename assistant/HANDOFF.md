# تسليم الشات بوت: اللي اتعمل واللي فاضل

## جزء الـ AI (عمر وأبانوب)

### اتعمل في الكود
- **ملف الخطوط الكامل (25 مسارًا و171 محطة):** اتضاف بالكامل بمحطاته ومواعيد الركوب الصبح في `data/knowledge.md` (قسم 9) وفي `data/chunks.jsonl` (بإجمالي **98 chunk** ثنائي اللغة: 49 عربي + 49 إنجليزي).
- `search.py` فيه البرومبت الوحيد واسترجاع أعلى `TOP = 6` قطع بـ NumPy cosine search، والسيرفر `app.py` بيستخدمه.
- اتضاف **Retry وميزانية وقت موحّدة (`REQUEST_BUDGET_SECONDS = 18.0`)** مشتركة بين `common.embed()` (`2 + 4 = 6s`) و`search.generate_answer()` (`2 + 4 + 6 = 12s`) مع `HTTP_TIMEOUT_MS = 12_000` لكل نداء، بحيث إجمالي الانتظار في أسوأ حالة يفضل أقل من `20s` ويخلص دايمًا قبل مهلة الباك إند (`25s`).
- `POST /chat` بياخد `question` (لحد 500 حرف) و`history` (لحد **10 رسايل = آخر 5 أسئلة وردودها** في الفرونت والباك والـ OpenAPI وملفات الاتفاق والـ AI) و`student_context`، وبيرجّع `answer` و`sources` و`needs_office`.
- `POST /reload` محمي بنفس `X-Internal-API-Key` لإعادة تحميل الـ index وتفريغ الكاش بدون ريستارت للسيرفر.
- صفحة التجربة المحلية `chat.html` بتبعت آخر 10 رسايل (5 أسئلة) `history` مع السؤال زي التطبيق الحقيقي.
- سكربت `check_kb_sync.py` بيتحقق قسمًا بقسمًا وخطًا بخطًا ومحطةً بمحطةً وميعادًا بميعادٍ إن `data/knowledge.md` و`data/chunks.jsonl` متطابقين 100% (ويدعم `--sync` لتحديث مواعيد المحطات تلقائيًا من `knowledge.md` في العربي والإنجليزي، و`build_index.py` بيرفض يبني الفهرس لو فيه أي اختلاف).
- أسئلة الخطوط الـ 8 في `test_bot.py` اتحولت من `manual` لـ `answer`.
- `/chat` مقفول من غير `X-Internal-API-Key` صح (`401`). لو `INTERNAL_API_KEY` مش متظبط على السيرفر بيرجّع `503`، مش بيفتح للكل. للتجربة المحلية بس: `ALLOW_NO_KEY=1`.
- السيرفر بيقوم حتى لو `GEMINI_API_KEY` ناقص. `/health` بيقول `degraded` وبيكتب المشكلة، و`/chat` بيرجّع `503`.
- التاريخ بتوقيت القاهرة (`Africa/Cairo`) باستخدام `tzdata`، فنسبة الاسترداد مش هتتغير الساعة 12 بالليل بتوقيت UTC.
- البوت بيستخدم `student_context` (بـ whitelist للمفاتيح الخمسة المسموحة فقط وحد 2500 حرف). لو مفيش بيانات بيقول "مش قادر أشوف ده" وبيوجّه لصفحة التطبيق.

### فاضل قبل الإطلاق الفعلي
1. **الخصوصية:** الـ free tier بتاع Gemini ممكن يستخدم الأسئلة في التدريب. قبل ما بيانات الطلبة الحقيقية تتبعت لازم مفتاح Gemini مدفوع (Paid Tier).
2. الـ 6 أسئلة المفتوحة في آخر `data/knowledge.md` مستنية تأكيد رسمي من مكتب النقل.
3. تجربة End-to-End حقيقية لايف بين الفرونت (`live` على 3000) ← الباك (`8000`) ← البوت (`8001`).

## شكل `student_context` (الباك بيبنيه من بيانات الطالب اللي عامل login)

الباك هو اللي يملّاه من الداتابيز حسب الـ `student_id` من الـ session، **مش** من اللي الطالب كتبه. البوت بياخد المفاتيح دي بس: `name`, `subscription`, `latest_payment`, `next_trip`, `open_requests`. أي حاجة تانية بتتشال (متبعتوش رقم قومي ولا تليفون ولا إيميل). الحد الأقصى 2500 حرف.

```json
{
  "name": "أحمد",
  "subscription": {"status": "active", "line": "المعادي 1", "stop": "...", "price_egp": 15000},
  "latest_payment": {"status": "rejected", "rejection_reason": "الإيصال مش واضح"},
  "next_trip": {"service_date": "2026-12-30", "direction": "outbound", "stop": "...", "time": "07:05",
                "campus_arrival": "08:30", "status": "not_started", "bus": {"plate": "..."}},
  "open_requests": [{"type": "refund", "status": "in_review"}]
}
```

- قيم `subscription.status`: `reserved` / `payment_review` / `active` / `expired` / `cancelled`.
- قيم `latest_payment.status`: `pending_review` / `approved` / `rejected`.
- مفتاح ناقص أو `null` معناه "مفيش بيانات"، والبوت هيقول إنه مش شايفها.

## حالة الربط مع الباك إند (`mohamed-ali/backend/app/modules/assistant/`)

البوابة الأساسية (`/api/v1/assistant/ask` + `rate_limit.py` + `student_context.py`) اندمجت على `main` وتم توحيد حد `history` إلى **10 رسائل (5 أسئلة وردودها)** في الفرونت (`schema.ts`) والباك (`schemas.py`) والـ AI (`app.py` / `search.py`)، كما تم نقل قراءة `SUTECH_AI_SERVICE_URL` و`SUTECH_AI_INTERNAL_API_KEY` إلى `Settings` في `app/core/config.py`.

## على جهازك قبل التشغيل
- ملف `assistant/.env` فيه مفاتيح حقيقية — **متضيفوش في git ولا تبعتوه في zip** (هو في `.gitignore`).
- شغّل `pip install -r requirements.txt`، ثم `python build_index.py`، وبعدين `uvicorn app:app --reload --port 8001`، وافتح `http://127.0.0.1:8001/health`.
