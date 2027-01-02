"""Every saved notification also goes out live: over the WebSocket to open tabs
("notification.new", so pages refresh at once instead of on their 10-second poll) and as a
Web Push to the person's phones and browsers that allowed it.

It hooks SQLAlchemy's commit, so the many places that add a Notification need no change, and
nothing goes out for work that was rolled back.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
import uuid
from typing import Any, Optional

from sqlalchemy import event, select
from sqlalchemy.orm import Session

log = logging.getLogger("suway.live")
_PENDING = "suway_new_notifications"

# ---- WebSocket tickets -------------------------------------------------------------------
# The site's pages are served through Vercel, which can't carry a WebSocket, so the browser
# connects to the API host directly. It has no cookie there; instead it asks (through the
# normal proxied API, with its cookie) for a one-time ticket that is good for 60 seconds.
_TICKET_TTL = 60
_tickets: dict[str, tuple[uuid.UUID, float]] = {}


def issue_ticket(account_id: uuid.UUID) -> str:
    now = time.monotonic()
    for k, (_, exp) in list(_tickets.items()):
        if exp < now:
            _tickets.pop(k, None)
    ticket = secrets.token_urlsafe(32)
    _tickets[ticket] = (account_id, now + _TICKET_TTL)
    return ticket


def redeem_ticket(ticket: Optional[str]) -> Optional[uuid.UUID]:
    if not ticket:
        return None
    item = _tickets.pop(ticket, None)
    if not item or item[1] < time.monotonic():
        return None
    return item[0]


# ---- After-commit fan-out ----------------------------------------------------------------
def _snapshot(n: Any) -> dict[str, Any]:
    return {"account_id": n.account_id, "kind": n.kind, "title": n.title, "body": n.body,
            "target": n.link_target, "target_id": n.link_id,
            "notification_id": str(n.id) if getattr(n, "id", None) else None}


@event.listens_for(Session, "after_flush")
def _collect(session: Session, _ctx) -> None:
    from app.modules.community.models import Notification

    items = [_snapshot(o) for o in session.new if isinstance(o, Notification)]
    if items:
        session.info.setdefault(_PENDING, []).extend(items)


@event.listens_for(Session, "after_rollback")
def _drop(session: Session) -> None:
    session.info.pop(_PENDING, None)


@event.listens_for(Session, "after_commit")
def _fire(session: Session) -> None:
    items = session.info.pop(_PENDING, None)
    if not items:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(_deliver(items))


async def _deliver(items: list[dict[str, Any]]) -> None:
    from app.realtime.broker import publish_user_event

    for item in items:
        try:
            await publish_user_event(item["account_id"], "notification.new", {
                "kind": item["kind"], "title": item["title"], "body": item["body"],
                "target": item["target"], "target_id": item["target_id"],
            })
        except Exception:  # a live update must never break the request that saved it
            log.exception("live notification failed")
    if os.getenv("SUTECH_WEB_PUSH", "on").lower() in {"0", "off", "false"}:
        return
    try:
        await send_push(items)
    except Exception:
        log.exception("web push failed")


# ---- Web Push ----------------------------------------------------------------------------
_ROUTES = {
    "home": "", "tracking": "tracking", "payment": "payment", "card": "card", "announcements": "announcements",
    "lines": "lines", "events": "events", "approvals": "approvals",
}


def push_url(target: Optional[str], target_id: Optional[str]) -> str:
    """The page a tap on the phone notification opens (the site's start page sends each person
    to their own home, so anything without its own page opens there)."""
    if target == "request" and target_id:
        return f"/ar/student/requests/{target_id}"
    if target == "complaint" and target_id:
        return f"/ar/student/complaints/{target_id}"
    if target == "child_day":
        return "/ar/parent/day"
    if target == "lines":
        return "/ar/student/lines"
    return "/ar"


async def send_push(items: list[dict[str, Any]]) -> None:
    from app.db.session import SessionFactory
    from app.modules.platform import keys
    from app.modules.platform.models import PushSubscription
    from app.modules.operations.service import utcnow

    account_ids = {i["account_id"] for i in items if i["account_id"]}
    if not account_ids:
        return
    async with SessionFactory() as session:
        subs = list((await session.scalars(select(PushSubscription).where(PushSubscription.account_id.in_(account_ids)))).all())
        if not subs:
            return
        pem = await keys.vapid_private_pem(session)
        contact = os.getenv("SUTECH_PUSH_CONTACT") or os.getenv("SUTECH_OTP_EMAIL_FROM") or "admin@suway.app"
        by_account: dict[Any, list[PushSubscription]] = {}
        for s in subs:
            by_account.setdefault(s.account_id, []).append(s)
        loop = asyncio.get_running_loop()
        dead: list[PushSubscription] = []
        ok: list[PushSubscription] = []
        for item in items:
            payload = json.dumps({"title": item["title"], "body": item["body"], "kind": item["kind"],
                                  "url": push_url(item["target"], item["target_id"]), "tag": item["notification_id"]},
                                 ensure_ascii=False)
            for sub in by_account.get(item["account_id"], []):
                status = await loop.run_in_executor(None, _send_one, sub.endpoint, sub.p256dh, sub.auth, payload, pem, contact)
                if status in (404, 410):
                    dead.append(sub)
                elif status and status < 300:
                    ok.append(sub)
        for s in dead:
            await session.delete(s)
        for s in ok:
            s.last_success_at = utcnow()
        if dead or ok:
            await session.commit()


_VAPID: dict[str, Any] = {}


def _send_one(endpoint: str, p256dh: str, auth: str, payload: str, pem: str, contact: str) -> int:
    try:
        from py_vapid import Vapid02
        from pywebpush import WebPushException, webpush
    except ImportError:
        return 0
    try:
        vapid = _VAPID.get(pem) or _VAPID.setdefault(pem, Vapid02.from_pem(pem.encode("ascii")))
        resp = webpush(
            subscription_info={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
            data=payload, vapid_private_key=vapid, vapid_claims={"sub": f"mailto:{contact}"}, ttl=3600, timeout=10,
        )
        return getattr(resp, "status_code", 201)
    except WebPushException as exc:
        return getattr(exc.response, "status_code", 0) if exc.response is not None else 0
    except Exception:
        log.exception("push send failed")
        return 0
