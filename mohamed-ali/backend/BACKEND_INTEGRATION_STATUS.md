# Backend integration status

This branch consolidates the shared backend and the review fixes/features listed in the December 7 review. The frontend contract in `frontend/openapi.json` is the reference for route names and response shapes.

## Integrated in the shared FastAPI application

- Session-based authentication and shared permission dependencies, including `hse`, `registration`, and `employee` roles.
- Operations, line deletion/merge, bus and driver management, events, attendance, trip lifecycle, GPS tracking, SOS, assistant, reports, statistics, payments, requests, cards, and violations are registered under `/api/v1`.
- Parent-approved refund workflow and complaint forwarding are represented in the shared request workflow.
- WebSocket updates use the authenticated session at `/api/v1/ws`; location, SOS, and notification events are delivered to connected accounts. Run a single Uvicorn worker for the in-memory broker.
- Alembic's shared metadata includes registered models. The integration migration adds the new fields and normalizes the guardian-waiting status.
- `scripts/seed_demo.py` includes clearly fake demo identities and sample data. Run it only in development/test mode.

## Setup

From `mohamed-ali/backend`, create and activate a Python 3.11+ environment, install `requirements.txt`, copy `.env.example` to `.env`, and start PostgreSQL using `docker compose up -d db`. Then run `alembic upgrade head`, `python scripts/seed_demo.py`, and `uvicorn app.main:app --reload`.

The API docs are at `/docs`, live health is `/api/v1/health/live`, and database readiness is `/api/v1/health/ready`. Demo accounts and the development OTP behavior are documented in `README.md`.

## Verification limits

Static Python compilation and whitespace validation pass in this checkout. The app, migrations, database seed, endpoint behavior, and frontend connection were not run here because this environment has no installed backend dependencies or PostgreSQL/Docker service. Report policy values are demo-only; production requires owner-approved policies, bank details, durable QR keys, SMS, and external AI credentials. The WebSocket broker is process-local and is suitable only for a single-worker demo unless replaced with shared pub/sub.
