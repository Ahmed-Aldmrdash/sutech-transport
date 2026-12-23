# Integration checklist and current limits

This file replaces the earlier handoff checklist, which described the backend before router registration, shared migrations, and the review fixes were completed. Current implementation details are in [BACKEND_INTEGRATION_STATUS.md](BACKEND_INTEGRATION_STATUS.md).

## Completed in the shared app

- Registered routers for the current frontend API contract.
- Added shared models and Alembic revisions; a fresh PostgreSQL 18 database migrated successfully.
- Added fake demo accounts and data; the seed command completed successfully in development mode.
- Implemented the reviewed roles, SOS, refund/guardian approval, complaint forwarding, event registration, bus-company drivers, line merge/delete, GPS updates, and reporting/statistics routes.
- Matched all 116 frontend API operations to registered backend routes.

## Before a live deployment

- Replace fake bank and student data with approved production values.
- Set production report policy, OTP/SMS delivery, stable QR signing keys, and external AI credentials.
- Use shared pub/sub if running more than one Uvicorn worker; the current WebSocket broker is in-process.
- On Windows, install WeasyPrint's native GTK/Pango libraries before using PDF export.
- Install optional `pgserver` to run the PostgreSQL-isolated test cases; without it those cases skip.

## Local verification snapshot

On Python 3.13 and PostgreSQL 18, fresh-schema migration, demo seed, application import, and OpenAPI route comparison succeeded. The current suite result is 113 passed, 15 skipped, and 2 PDF tests unable to load GTK's `libgobject` because that Windows native dependency is absent. This is an environment issue, not a passing PDF export check.
