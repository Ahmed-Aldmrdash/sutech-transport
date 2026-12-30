# تشغيل المشروع لايف على ويندوز

## المتطلبات
- Python 3.11 للباك إند، Python 3.12 للمساعد
- Node.js 20+
- Docker Desktop
- Git

## ١) الباك إند

```powershell
cd mohamed-ali/backend
Copy-Item .env.example .env
# ضيف SUTECH_AI_INTERNAL_API_KEY في .env (لازم تساوي INTERNAL_API_KEY في assistant/.env)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker compose up -d db
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m scripts.seed_demo
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

- الـ API والـ docs: http://127.0.0.1:8000/docs
- لازم تشوف أقسام غير health (auth / operations / violations / assistant / reports / stats). لو شفت health بس، يبقى فيه خادم قديم ماسك البورت 8000:

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen | Select -ExpandProperty OwningProcess | ForEach-Object { Stop-Process -Id $_ -Force }
```

- لو ظهر `password authentication failed for user sutech`: فيه حاوية قديمة على نفس البورت. امسحها الأول:

```powershell
docker ps
```

## ٢) المساعد الذكي

```powershell
cd assistant
Copy-Item .env.example .env
# ضيف GEMINI_API_KEY و INTERNAL_API_KEY في .env (نفس قيمة SUTECH_AI_INTERNAL_API_KEY في الباك)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe build_index.py
.\.venv\Scripts\python.exe -m uvicorn app:app --port 8001
```

- صفحة الشات: http://127.0.0.1:8001
- فحص الحالة: http://127.0.0.1:8001/health ولازم `index_loaded` يكون true

## ٣) الواجهة

```powershell
cd frontend
npm install
npm run dev
```

- افتح http://localhost:3000 — بكلمة localhost مش 127.0.0.1، لأن CORS في الباك إند مسموح لـ `http://localhost:3000` بس.
- ملف `.env.local` لازم يكون مضبوط على الوضع live ومشير للباك إند على 8000.

## الدخول للتجربة

- طالب: `240100101`
- الرمز بيظهر في رد `POST /api/v1/auth/otp` (الواجهة في الوضع live مش بتعرضه).
- الـ API بيرفض أي طلب من غير Origin مسموح (`CSRF_ORIGIN_REJECTED`)، فلو بتجرب من PowerShell ضيف الهيدر:

```powershell
(Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/auth/otp -ContentType 'application/json' -Headers @{Origin='http://localhost:3000'} -Body '{"identifier":"240100101"}') | ConvertTo-Json -Compress
```

## ملاحظة معروفة

الصفحة الرئيسية للطالب بتعرض "حدثت مشكلة" رغم إن كل الطلبات بترجع 200. السبب إن `pickup_time` راجع `07:30:00` والـ contract بيطلب `HH:MM` — مشكلة في موديول الاشتراكات، مش في الإعداد.
