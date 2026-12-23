# Backend integration status

The shared backend and the December review features are implemented in this folder. The frontend contract in `frontend/openapi.json` is the reference for endpoints, request/response shapes, and permission roles.

## Integrated

- Shared session login, role checks (`hse`, `registration`, `employee` included), CSRF protection, and signed device GPS validation.
- Lines, stops, buses, drivers, trips, attendance, absences, GPS tracking, SOS, events and registration, notifications, discipline, announcements, users, assistant, reports, statistics, subscriptions, payments, cards, requests, and violations.
- Creating a line now follows the frontend form and writes the line, bus, driver, ordered stops, and active assignment together. The form does not collect driver license information, so the driver remains ineligible until the bus company supplies verified license data.
- Refunds wait for guardian approval; complaints can be forwarded to the agreed offices; HSE handles model permits.
- Closed the 12 December review gaps: event listing now handles both selected models and matches the frontend response, registration cannot be opened twice, and report route parameters match the contract.
- Employee accounts can use the contract-approved rider endpoints; free employee subscriptions wait for office approval without a receipt, and transport staff can review only those free requests.
- Corrected bus seat capacities and response fields for health, student lists, SOS reporters, trip counts, and bus-company event requests. Demo seeding now creates 23 clearly synthetic routes and the missing office role accounts.
- Authenticated WebSocket at `/api/v1/ws` publishes location, SOS, and notification events. Its broker is process-local, so the demo must use one Uvicorn worker.
- Alembic revisions create the shared schema and apply the review changes. The fake-data seed is `python -m scripts.seed_demo` and only runs in development/test mode.

## Setup

From this folder, create and activate a Python 3.11+ environment, install `requirements.txt`, copy `.env.example` to `.env`, then start PostgreSQL with `docker compose up -d db`. Run `alembic upgrade head`, `python -m scripts.seed_demo`, and `uvicorn app.main:app --reload`.

API docs are at `/docs`; health endpoints are `/api/v1/health/live` and `/api/v1/health/ready`.

## Verification performed

- The app imports successfully and generates OpenAPI.
- All 116 frontend contract operations have a corresponding registered backend route.
- Recursive comparison of all frontend request bodies found no field or required-field mismatches.
- PostgreSQL 18 fresh-database migration through the latest revision and fake-data seeding both succeeded.
- Python compilation and `git diff --check` passed.
- Test suite: 113 passed, 15 skipped, 2 failed. Both failures are PDF export checks because Windows lacks WeasyPrint's native `libgobject`/GTK libraries. The skipped tests require optional `pgserver`, which is not installed. Direct PostgreSQL integration for line creation also passed.

## Runtime constraints

The integration run used fake local accounts and a separate throwaway database. No real team data or production credentials were used. Reports policy and bank values are demo-only; production still needs approved policy and payment settings, durable QR signing keys, SMS delivery, and the external AI service. Install GTK/Pango on Windows to enable WeasyPrint PDF export. Use one Uvicorn worker for WebSocket events unless the broker is changed to shared pub/sub.
