# Backend contribution workflow

The shared backend uses FastAPI, Python 3.11+, async SQLAlchemy 2, asyncpg, and PostgreSQL 18. Keep feature work inside the existing module that owns that behavior, and use `../frontend/openapi.json` as the contract.

## Module map

| Module | Responsibility |
| --- | --- |
| `app/modules/auth/` | OTP, session authentication, roles, CSRF |
| `app/modules/operations/` | Lines, buses, drivers, trips, timetables, attendance, absences, events |
| `app/modules/tracking/` | GPS ingestion and rider tracking |
| `app/modules/sos/` | SOS creation, visibility, and handling |
| `app/modules/subscriptions/` | Subscriptions, payments, cards, requests, complaints, refunds, permits, violations |
| `app/modules/community/` | Users, announcements, notifications, discipline, event registration |
| `app/modules/assistant/` | Assistant API integration and history |
| `app/modules/reports/`, `app/modules/stats/` | Reports, dashboards, and watchlists |
| `app/api/v1/`, `app/db/`, `app/common/` | Application setup, shared database, API assembly, common schemas and errors |

## Rules for changes

1. Match paths, roles, request bodies, response fields, error codes, timestamps, and idempotency requirements to the frontend contract.
2. Use the existing async database session and shared authentication. Do not add MySQL, a separate JWT login, or a duplicate router for an existing operation.
3. Put shared ORM models on the common SQLAlchemy metadata and add a reviewed Alembic revision for schema changes.
4. Add state-changing routes with the shared CSRF/origin dependency and enforce ownership and role checks inside the route's policy.
5. Keep fake values visibly fake and restrict the demo seed to development/test.
6. Before review, run compilation, the applicable tests, Alembic upgrade on a fresh PostgreSQL database, and compare generated OpenAPI against `../frontend/openapi.json`.

See [BACKEND_INTEGRATION_STATUS.md](BACKEND_INTEGRATION_STATUS.md) for the current integration and test environment limitations.
