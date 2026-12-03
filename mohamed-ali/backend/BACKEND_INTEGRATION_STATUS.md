# Backend integration status

This branch is a review and integration handoff based on `main` at `b08508b`, Abdullah's
`abdullah-main-integration` at `9c055eb`, Mahmoud's `mahmoud/security-backend` at `99240ae`,
Nabil's `nabil_operations_submission.zip`, and Ahmed Shafiq's async candidate files from
`Ahmed-Shafiq--backend`.

## Integrated in the shared FastAPI application

- Mahmoud's session authentication, role checks, CSRF/GPS security, and SOS module already
  live under `mohamed-ali/backend/app/modules`.
- Nabil's operations and tracking modules from the supplied ZIP are placed under
  `app/modules/operations` and `app/modules/tracking`.
- Abdullah's assistant, reports, and statistics modules are copied from his named handoff commit.
- The shared API router now registers auth, health, operations, tracking, SOS, assistant,
  reports, statistics, and subscription/payment/request routers under `/api/v1`.
- The application applies the browser-origin CSRF check to unsafe requests while exempting
  signed device GPS ingestion; CORS permits the GPS signature headers.
- The operations service no longer hides missing or incompatible database tables as zero seats,
  no subscription, or no open SOS. Database integration errors now surface for correction.
- The frontend contract's subscription status `payment_review` is used in active operations and
  reports queries.

Shafiq's async subscription, payment, digital-card, student-request, and violation module is now
ported to `app/modules/subscriptions/router.py` and registered in the shared API. It uses
Mahmoud's session auth, Nabil's `lines`/`line_id`, and the frontend subscription states. The
original submissions remain under `submission_drafts/ahmed-shafiq/` as review references.

## Not ready to claim as a complete live system

- The initial Alembic revision now creates the registered shared model metadata for a fresh
  database. It has not been applied to a live team database. The revision's downgrade drops that
  initial schema and must not be used against a database containing retained data.
- Parent-child approvals require a verified guardian-to-student account link. The current auth
  schema only stores guardian contact text, so the parent endpoints return no linked children until
  that relationship is designed and provisioned.
- Abdullah documented decisions needed for attendance, occupancy, and finance reports. The
  affected reports return `503 POLICY_REQUIRED` until those business rules are confirmed.
- Statistics overviews now read SOS, event, violation, request, and GPS state from the shared tables.
  The assistant request limiter has a persisted table, and development mode uses a clearly labeled
  local FAQ response when the external AI service is unavailable.
- Development mode provides explicit sample report rules, fake payment instructions, an ephemeral
  QR signing key, and a local assistant fallback. Production still requires owner-approved report
  rules, bank details, durable QR signing keys, SMS delivery, and the external AI service.
- The frontend is intentionally configured for mock mode by default. Setting it to live mode
  before its full endpoint set exists will produce API errors for unfinished features.
- The demo seed has not been run against a live PostgreSQL instance in this environment. Real GPS
  devices, real SMS, external AI, and Windows PDF export still need their production services.

## Local setup

Copy `.env.example` to `.env`, install `requirements.txt`, start PostgreSQL with
`docker compose up -d db`, then run `alembic upgrade head` and
`uvicorn app.main:app --reload`. The initial migration creates registered shared model tables on a fresh database. Confirm the
team database is empty or backed up before applying it; this revision has not been applied here.
