# Backend team integration

The shared FastAPI backend is under `app/` and all HTTP APIs are registered beneath `/api/v1`. The authoritative contract is `../frontend/openapi.json`.

## Shared implementation

- `app/modules/auth/`: OTP, session cookies, and shared role checks.
- `app/modules/operations/` and `app/modules/tracking/`: routes, trips, buses, attendance, and GPS.
- `app/modules/sos/`: emergency reports and authorized visibility.
- `app/modules/subscriptions/`: subscriptions, payments, digital cards, student/parent requests, and violations.
- `app/modules/community/`: users, announcements, notifications, discipline, and events.
- `app/modules/assistant/`, `reports/`, and `stats/`: assistant gateway, reports, and dashboards.
- `app/api/v1/router.py`: shared router registration; `alembic/versions/`: database revisions.

## Integration workflow

1. Keep feature changes in the owning module and follow the exact frontend request/response contract.
2. Use the shared async SQLAlchemy session and authenticated account/role dependencies. Do not add a second auth system or database.
3. Add or update Alembic migrations when models change. Review the migration against a fresh PostgreSQL database before merging.
4. Run `python -m compileall app alembic scripts`, `python -m pytest tests -q`, and compare the generated `/openapi.json` with the frontend contract.
5. Keep demo-only data and settings clearly labeled; never use real payment, student, or account details in fixtures.

For a local environment and known verification limits, see [README.md](README.md) and [BACKEND_INTEGRATION_STATUS.md](BACKEND_INTEGRATION_STATUS.md).
