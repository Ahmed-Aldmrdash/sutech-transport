"""Pages report their crashes here, so a broken page shows up in the server log (and in Sentry
when it is turned on) instead of only on the student's phone."""
from __future__ import annotations

import logging
import time
from collections import deque
from typing import Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

router = APIRouter(tags=["health"])
log = logging.getLogger("suway.client")
_recent: deque[float] = deque(maxlen=200)


class ClientError(BaseModel):
    message: str = Field(max_length=500)
    path: str = Field(max_length=300)
    digest: Optional[str] = Field(default=None, max_length=100)
    stack: Optional[str] = Field(default=None, max_length=4000)
    user_agent: Optional[str] = Field(default=None, max_length=300)


@router.post("/client-errors", status_code=202)
async def post_client_error(body: ClientError, request: Request):
    now = time.monotonic()
    # At most 200 reports a minute in all: a crash loop on many phones can't flood the log.
    while _recent and now - _recent[0] > 60:
        _recent.popleft()
    if len(_recent) >= 200:
        return {"accepted": False}
    _recent.append(now)
    log.error("client error on %s: %s (digest %s)\n%s", body.path, body.message, body.digest, body.stack or "")
    try:
        import sentry_sdk

        if sentry_sdk.is_initialized():
            with sentry_sdk.new_scope() as scope:
                scope.set_tag("source", "browser")
                scope.set_extra("path", body.path)
                scope.set_extra("stack", body.stack)
                sentry_sdk.capture_message(f"Browser: {body.message}", level="error", scope=scope)
    except ImportError:
        pass
    return {"accepted": True}
