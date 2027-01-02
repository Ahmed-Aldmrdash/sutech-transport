from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
import os

from fastapi import Depends, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.common.errors import (
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from app.common.i18n import RequestLanguageMiddleware
from app.core.config import settings
from app.db.session import SessionFactory, engine
from app.modules.auth.dependencies import csrf_for_unsafe_methods
from app.modules.tracking.service import OperationsSOSGateway
from app.modules.reports import policy as reports_policy
from app.modules.reports.policy import ReportsPolicy
from app.modules.auth.service import SESSION_COOKIE, get_session_account
from app.realtime.broker import websocket_stream
from app.modules.platform import live


if os.getenv("SENTRY_DSN"):
    # Error tracking: every unhandled server error reaches Sentry with its request, no personal data.
    import sentry_sdk

    sentry_sdk.init(
        dsn=os.environ["SENTRY_DSN"],
        environment=os.getenv("SENTRY_ENVIRONMENT", settings.environment),
        release=os.getenv("SUTECH_VERSION") or os.getenv("RAILWAY_GIT_COMMIT_SHA"),
        traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.05")),
        send_default_pii=False,
    )


if settings.environment in {"development", "test"} and not os.getenv("REPORTS_POLICY_JSON"):
    # Explicit local-demo assumptions; production still requires owner-approved settings.
    reports_policy.configure(ReportsPolicy(
        rode_states=("boarded", "checked_out"),
        suspended_handling="count_in_subscribers_only",
        seat_capacity="current_assignments_for_history",
        finance_staff_roles=("super_admin", "transport_admin", "finance", "secretary_general"),
        finance_not_paid_basis="reserved_without_approved_payment",
        finance_refund_timestamp="requested_at",
    ))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.sos_gateway = OperationsSOSGateway()
    yield
    await engine.dispose()


app = FastAPI(
    title="SUtech Transport API",
    description="Backend API for SUtech Transport",
    version="1.0.0",
    openapi_url="/openapi.json",
    docs_url="/docs",
    redoc_url=None,
    lifespan=lifespan,
    dependencies=[Depends(csrf_for_unsafe_methods)],
)

app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Idempotency-Key",
        "Accept-Language",
        "X-CSRF-Token",
        "X-Device-Id",
        "X-Timestamp",
        "X-Nonce",
        "X-Signature",
    ],
)

app.add_middleware(RequestLanguageMiddleware)

app.include_router(api_router, prefix=settings.api_v1_prefix)


@app.websocket(f"{settings.api_v1_prefix}/ws")
async def authenticated_live_events(websocket: WebSocket) -> None:
    # Browsers send cookies on cross-origin WebSockets, so the Origin must be checked here.
    origin = websocket.headers.get("origin")
    if origin not in settings.cors_origins:
        await websocket.close(code=4403, reason="Origin not allowed")
        return
    token = websocket.cookies.get(SESSION_COOKIE)
    # A page served from another host (Vercel) has no cookie here: it brings a one-time ticket.
    ticket_account = live.redeem_ticket(websocket.query_params.get("ticket"))
    if ticket_account is not None:
        account_id = ticket_account
    else:
        try:
            async with SessionFactory() as session:
                account, _ = await get_session_account(session, token)
            account_id = account.id
        except Exception:
            await websocket.close(code=4401, reason="Sign in required")
            return
    try:
        await websocket_stream(websocket, account_id)
    except WebSocketDisconnect:
        return
