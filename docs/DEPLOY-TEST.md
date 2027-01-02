# نشر نسخة تجريبية للفريق (Azure + Vercel)

نسخة حقيقية (فرونت + باك + المساعد + قاعدة بيانات) عشان الفريق يجربها من موبايلاتهم. **بيانات تجريبية بس**، ومش هي الإطلاق الرسمي.

## الشكل

```
الموبايل ──> Vercel (الفرونت)  ──/api/v1/*──>  Azure VM: Caddy (HTTPS) ──> الباك (8000) ──> المساعد (127.0.0.1:8001)
                                                                           └──> PostgreSQL (على نفس السيرفر)
```

- الفرونت بيكلم الباك من خلال نفس رابطه (`API_PROXY_TARGET`)، فكوكي الدخول بتبقى تبع موقع الفرونت (مطلوب عشان `SameSite=Lax`).
- السيرفر: `Standard_B2ats_v2` (من الخدمات المجانية في Azure for Students، 12 شهر)، وعليه 2 GB swap.
- مفيش SMS لسه: `SUTECH_DEMO_LOGIN=true` في الباك و`NEXT_PUBLIC_DEMO_LOGIN=true` في الفرونت بيظهروا كود الدخول على الشاشة. **ممنوع في الإطلاق الرسمي.**

## ١) السيرفر (Azure Cloud Shell، Bash)

```bash
git clone https://github.com/Ahmed-Aldmrdash/sutech-transport.git
bash sutech-transport/deploy/azure-create.sh
```

- هيطلب مفتاح Gemini **جديد** (مش بيظهر وانت بتكتبه). كل المفاتيح التانية بتتعمل لوحدها على السيرفر في `/opt/suway/deploy/.env`، ومش بتترفع على GitHub.
- في الآخر بيطبع عنوان الباك: `https://suway-test.<region>.cloudapp.azure.com`.
- متغيرات اختيارية قبل الأمر: `FRONTEND_ORIGIN=https://...` (رابط الفرونت)، `BRANCH=...`، `REGIONS="..."`.

## ٢) الفرونت (مشروع Vercel جديد، مش الديمو)

Root directory = `frontend`، والمتغيرات:

| المتغير | القيمة |
| --- | --- |
| `NEXT_PUBLIC_API_MODE` | `live` |
| `NEXT_PUBLIC_API_BASE_URL` | رابط مشروع Vercel نفسه، مثلاً `https://suway-live.vercel.app` |
| `API_PROXY_TARGET` | عنوان الباك من الخطوة ١ |
| `NEXT_PUBLIC_DEMO_LOGIN` | `true` |
| `NEXT_PUBLIC_MAP_TILE_URL` | `https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png` |
| `NEXT_PUBLIC_MAP_ATTRIBUTION` | `&copy; OpenStreetMap contributors &copy; CARTO` |

لازم `FRONTEND_ORIGIN` في السيرفر يساوي `NEXT_PUBLIC_API_BASE_URL` (وإلا الباك بيرفض الطلبات `CSRF_ORIGIN_REJECTED`). لو اتغير: عدّل `SUTECH_CORS_ORIGINS` في `/opt/suway/deploy/.env` وبعدين `docker compose up -d`.

## تحديث السيرفر بعد أي merge

```bash
ssh azureuser@<عنوان السيرفر>
sudo bash /opt/suway/deploy/setup-vm.sh <عنوان السيرفر> <رابط الفرونت> main
```

بيحدّث الكود ويعيد التشغيل، ومش بيمسح الداتا ولا المفاتيح. البيانات التجريبية بتتحمّل مرة واحدة بس (لما القاعدة تكون فاضية).

## أوامر مفيدة على السيرفر

```bash
cd /opt/suway/deploy
sudo docker compose ps             # حالة الخدمات
sudo docker compose logs -f app    # لوج الباك والمساعد
sudo docker compose down -v && sudo docker compose up -d   # مسح كل الداتا والبدء من جديد
```

لوقف الصرف من الرصيد: امسح الـ resource group `suway-test-rg` من بوابة Azure.
