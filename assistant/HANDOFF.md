# تسليم الشات بوت: اللي اتعمل واللي فاضل

## جزء الـ AI (عمر وأبانوب)

### اتعمل في الكود
- `search.py` فيه البرومبت الوحيد، والسيرفر `app.py` بيستخدمه.
- `POST /chat` بياخد `question` و`history` (لحد 6 رسايل) و`student_context`، وبيرجّع `answer` و`sources` و`needs_office`.
- لو Gemini فشل بيرجّع 503.
- `/chat` مقفول من غير `X-Internal-API-Key` صح (401). لو `INTERNAL_API_KEY` مش متظبط على السيرفر بيرجّع 503، مش بيفتح للكل. للتجربة المحلية بس: `ALLOW_NO_KEY=1`.
- السيرفر بيقوم حتى لو `GEMINI_API_KEY` ناقص. `/health` بيقول `degraded` وبيكتب المشكلة، و`/chat` بيرجّع 503.
- التاريخ بتوقيت القاهرة (`Africa/Cairo`)، فنسبة الاسترداد مش هتتغير الساعة 12 بالليل بتوقيت UTC.
- البوت بيستخدم `student_context` (الشكل تحت). لو مفيش بيانات بيقول "مش قادر أشوف ده" وبيوجّه لصفحة التطبيق.
- `tzdata` اتضاف في `requirements.txt`، لازم `pip install -r requirements.txt` تاني.

### فاضل (محتاج حد)
1. **ملف الخطوط (أهم حاجة).** محتاجين ملف Routes من أحمد (23 خط بمحطاتهم ومواعيد الركوب).
   - ضيفوه في `data/knowledge.md` أو chunk لكل خط في `chunks.jsonl`.
   - شغّلوا `python build_index.py`.
   - حوّلوا أسئلة الخطوط في `test_bot.py` من `manual` لـ `answer`.
2. شغّلوا `python test_bot.py` و`python test_history.py` بعد التعديل، وراجعوا `results.csv`.
3. الـ 6 أسئلة المفتوحة في آخر `knowledge.md` مستنية مكتب النقل.
4. **الخصوصية:** الـ free tier بتاع Gemini ممكن يستخدم الأسئلة في التدريب. قبل ما بيانات الطلبة الحقيقية تتبعت لازم مفتاح مدفوع.
5. تجربة أول طلب حقيقي بين الباك والـ AI مع أحمد.

## شكل `student_context` (الباك بيبنيه من بيانات الطالب اللي عامل login)

الباك هو اللي يملّاه من الداتابيز حسب الـ `student_id` من الـ session، **مش** من اللي الطالب كتبه. البوت بياخد المفاتيح دي بس: `name`, `subscription`, `latest_payment`, `next_trip`, `open_requests`. أي حاجة تانية بتتشال (متبعتوش رقم قومي ولا تليفون ولا إيميل). الحد الأقصى 2500 حرف.

```json
{
  "name": "أحمد",
  "subscription": {"status": "active", "line": "المعادي", "stop": "...", "price_egp": 15000},
  "latest_payment": {"status": "rejected", "rejection_reason": "الإيصال مش واضح"},
  "next_trip": {"service_date": "2026-12-01", "direction": "outbound", "stop": "...", "time": "06:50",
                "campus_arrival": "08:30", "status": "approaching", "eta_minutes": 7, "bus": {"plate": "..."}},
  "open_requests": [{"type": "refund", "status": "in_review"}]
}
```

- قيم `subscription.status`: `reserved` / `payment_review` / `active` / `expired` / `cancelled` (زي الاتفاقية).
- قيم `latest_payment.status`: `pending_review` / `approved` / `rejected`.
- مفتاح ناقص أو `null` معناه "مفيش بيانات"، والبوت هيقول إنه مش شايفها.

## جزء الباك (عبدالله) — `mohamed-ali/backend/app/modules/assistant/`

الموجود دلوقتي مش هيشتغل مع السيرفر الجديد:

1. `service.py` بيبعت `{"question": ...}` بس. لازم يبعت كمان:
   - `history`: آخر 6 رسايل للطالب ده من جدول `ChatHistory`، بشكل `[{"role": "user"|"assistant", "text": ...}]`.
   - `student_context`: من الاشتراك والدفع والرحلة الجاية بتوع الطالب (الأشكال فوق).
2. الرد: يقرا `answer` (مش `response` بس) ويرجّع للفرونت `answer` و`sources` و`needs_office`. السيرفر لسه بيرجّع `response` كمان للتوافق.
3. `schemas.py`: `question` الحد الأقصى فيه 2000 والـ AI بيرفض أكتر من **500** (422). خليه 500.
4. العنوان الافتراضي `http://127.0.0.1:8000` غلط. السيرفر على **8001**. اظبطوا `SUTECH_AI_SERVICE_URL`.
5. `SUTECH_AI_INTERNAL_API_KEY` لازم تساوي `INTERNAL_API_KEY` اللي على سيرفر الـ AI، ودلوقتي من غيرها الرد 401.
6. الـ router مش متسجل في `app/api/v1/router.py`، والـ auth فيه بيستخدم bearer بينما باقي الباك session. لازم يتوحدوا قبل التسجيل.
7. لو الـ AI رجّع غير 200 الباك بيرجّع 503، وده مظبوط.

## على جهازك قبل الرفع
- ملف `assistant/.env` فيه مفاتيح حقيقية. **متضيفوش في git ولا تبعتوه في zip.** هو في `.gitignore` بالفعل. لو اتبعت لحد، غيّروا مفتاح Gemini.
- شغّل `pip install -r requirements.txt`، وبعدين `uvicorn app:app --reload --port 8001`، وافتح `http://127.0.0.1:8001/health`.
