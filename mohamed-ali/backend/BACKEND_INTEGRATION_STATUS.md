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
  reports, and statistics routers under `/api/v1`.
- The application applies the browser-origin CSRF check to unsafe requests while exempting
  signed device GPS ingestion; CORS permits the GPS signature headers.
- The operations service no longer hides missing or incompatible database tables as zero seats,
  no subscription, or no open SOS. Database integration errors now surface for correction.
- The frontend contract's subscription status `payment_review` is used in active operations and
  reports queries.

Ahmed Shafiq's async candidates are saved in `submission_drafts/ahmed-shafiq/` for review. They
are **not active modules** because they still use a different identity/transport schema
(`users`, `routes`, `route_id`, `user_id`) and non-contract status names. The active backend uses
Mahmoud's `auth_accounts`, Nabil's `lines`/`line_id`, and the frontend's
`reserved`/`payment_review`/`active` statuses. Importing the candidates as-is would create two
incompatible schemas and an auth bypass shim.

## Not ready to claim as a complete live system

- The only Alembic revision currently in the shared foundation is empty. No feature tables are
  created yet, and no consolidated schema migration has been generated or applied.
- Subscriptions, payments, digital cards, student/parent requests, and violations do not yet have
  active shared routers and models. The Shafiq candidate remains draft-only.
- Abdullah documented decisions needed for attendance, occupancy, and finance reports. The
  affected reports return `503 POLICY_REQUIRED` until those business rules are confirmed.
- Statistics overviews need SOS/event/violation/queue data providers. These currently return
  `503 OVERVIEW_SOURCE_MISSING`; assistant needs its rate-limit table and a running AI service.
- Nabil operations reads the shared `subscriptions` table. Until its model and migration are
  integrated, operations endpoints depending on subscription data cannot be demonstrated
  reliably.
- The frontend is intentionally configured for mock mode by default. Setting it to live mode
  before its full endpoint set exists will produce API errors for unfinished features.
- The team database, full end-to-end browser flow, report exports on Windows, and real AI/GPS
  services have not been verified here.

## Local setup

Copy `.env.example` to `.env`, install `requirements.txt`, start PostgreSQL with
`docker compose up -d db`, then run `alembic upgrade head` and
`uvicorn app.main:app --reload`. The current migration is empty, so this starts the service but
does not create feature tables. Do not present it as a completed database setup until the shared
models are reconciled and a reviewed migration replaces the empty revision.
