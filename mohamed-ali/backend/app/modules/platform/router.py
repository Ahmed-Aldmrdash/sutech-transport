"""Live-update tickets, Web Push sign-up, and the Transportation office's GPS device registry."""
from __future__ import annotations

import re
import uuid
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.audit import write_audit
from app.db.session import get_db_session
from app.modules.auth.dependencies import get_current_account, require_roles, require_same_origin
from app.modules.auth.models import Account
from app.modules.operations.models import Bus
from app.modules.operations.service import err, utcnow
from app.modules.platform import keys, live  # noqa: F401  (live registers the commit hooks)
from app.modules.platform.models import GpsDevice, PushSubscription
from app.security.gps import GPS_INGEST_PATH

router = APIRouter(tags=["platform"])
csrf = Depends(require_same_origin)
office_view = require_roles("transport_admin", "super_admin")
transport_only = require_roles("transport_admin")
DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
ONLINE_FOR = timedelta(minutes=2)


# ---- Live updates ------------------------------------------------------------------------
@router.post("/live/ticket", dependencies=[csrf])
async def post_live_ticket(account: Account = Depends(get_current_account)):
    return {"ticket": live.issue_ticket(account.id), "expires_in": 60}


# ---- Web Push ----------------------------------------------------------------------------
class PushKeys(BaseModel):
    p256dh: str = Field(min_length=10, max_length=255)
    auth: str = Field(min_length=4, max_length=255)


class PushSubscriptionIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000, pattern=r"^https://")
    keys: PushKeys
    user_agent: Optional[str] = Field(default=None, max_length=255)


class PushEndpointIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000)


@router.get("/push/public-key")
async def get_push_key(session: AsyncSession = Depends(get_db_session), _: Account = Depends(get_current_account)):
    return {"public_key": await keys.vapid_public_key(session)}


@router.post("/push/subscriptions", status_code=201, dependencies=[csrf])
async def post_push_subscription(body: PushSubscriptionIn, session: AsyncSession = Depends(get_db_session),
                                 account: Account = Depends(get_current_account)):
    row = await session.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if row is None:
        row = PushSubscription(account_id=account.id, endpoint=body.endpoint, p256dh=body.keys.p256dh,
                               auth=body.keys.auth, user_agent=body.user_agent)
        session.add(row)
    else:  # the same browser signed in as someone else: it now belongs to them
        row.account_id, row.p256dh, row.auth, row.user_agent = account.id, body.keys.p256dh, body.keys.auth, body.user_agent
    await session.commit()
    count = len((await session.scalars(select(PushSubscription.id).where(PushSubscription.account_id == account.id))).all())
    return {"subscribed": True, "devices": count}


@router.post("/push/subscriptions/remove", dependencies=[csrf])
async def remove_push_subscription(body: PushEndpointIn, session: AsyncSession = Depends(get_db_session),
                                   account: Account = Depends(get_current_account)):
    await session.execute(delete(PushSubscription).where(
        PushSubscription.endpoint == body.endpoint, PushSubscription.account_id == account.id))
    await session.commit()
    return {"subscribed": False}


@router.post("/push/test", dependencies=[csrf])
async def post_push_test(session: AsyncSession = Depends(get_db_session), account: Account = Depends(get_current_account)):
    """Sends "notifications work" to the person's own devices, from the settings page."""
    from app.modules.subscriptions.router import notify

    notify(session, account.id, "announcement", "الإشعارات تعمل", "ستصلك الإشعارات هنا عند حدوث أي جديد يخصك.", "home", None)
    await session.commit()
    return {"sent": True}


# ---- GPS devices -------------------------------------------------------------------------
class GpsDeviceIn(BaseModel):
    device_id: str = Field(min_length=3, max_length=64)
    bus_id: uuid.UUID
    label: Optional[str] = Field(default=None, max_length=120)


class GpsDevicePatch(BaseModel):
    bus_id: Optional[uuid.UUID] = None
    label: Optional[str] = Field(default=None, max_length=120)
    is_active: Optional[bool] = None


def _device_out(d: GpsDevice, bus: Optional[Bus]) -> dict:
    now = utcnow()
    if not d.is_active:
        state = "off"
    elif d.last_seen_at is None:
        state = "never"
    elif now - d.last_seen_at <= ONLINE_FOR:
        state = "online"
    else:
        state = "stale"
    return {
        "gps_device_id": str(d.id), "device_id": d.device_id, "label": d.label, "active": d.is_active, "state": state,
        "bus": {"bus_id": str(bus.id), "plate": bus.plate_number} if bus else None,
        "last_seen_at": d.last_seen_at,
        "last_location": {"lat": d.last_lat, "lng": d.last_lng} if d.last_lat is not None and d.last_lng is not None else None,
        "created_at": d.created_at, "key_version": d.key_version,
    }


async def _secret_out(session: AsyncSession, d: GpsDevice) -> dict:
    master = await keys.gps_master_key(session)
    return {"device_id": d.device_id, "secret": keys.derive_gps_secret(master, d.device_id, d.key_version),
            "ingest_path": GPS_INGEST_PATH}


async def _attach_bus(session: AsyncSession, d: GpsDevice, bus_id: Optional[uuid.UUID]) -> Optional[Bus]:
    if d.bus_id and d.bus_id != bus_id:
        old = await session.get(Bus, d.bus_id)
        if old and old.gps_device_id == d.device_id:
            old.gps_device_id = None
    bus = None
    if bus_id:
        bus = await session.get(Bus, bus_id)
        if not bus or not bus.is_active:
            raise err(404, "BUS_NOT_FOUND")
        other = await session.scalar(select(GpsDevice).where(GpsDevice.bus_id == bus_id, GpsDevice.id != d.id,
                                                              GpsDevice.is_active.is_(True)))
        if other:
            raise err(409, "BUS_HAS_DEVICE", "This bus already has an active GPS device")
        bus.gps_device_id = d.device_id
    d.bus_id = bus_id
    return bus


@router.get("/admin/gps-devices")
async def get_gps_devices(session: AsyncSession = Depends(get_db_session), _: Account = Depends(office_view)):
    devices = list((await session.scalars(select(GpsDevice).order_by(GpsDevice.created_at.desc()))).all())
    buses = {b.id: b for b in (await session.scalars(select(Bus).where(Bus.id.in_([d.bus_id for d in devices if d.bus_id] or [uuid.uuid4()])))).all()}
    items = [_device_out(d, buses.get(d.bus_id)) for d in devices]
    return {"items": items, "online": sum(1 for i in items if i["state"] == "online"), "ingest_path": GPS_INGEST_PATH}


@router.post("/admin/gps-devices", status_code=201, dependencies=[csrf])
async def post_gps_device(body: GpsDeviceIn, session: AsyncSession = Depends(get_db_session),
                          actor: Account = Depends(transport_only)):
    device_id = body.device_id.strip()
    if not DEVICE_ID_RE.match(device_id):
        raise err(422, "DEVICE_ID_INVALID", "Letters, digits, - and _ only (3-64)")
    if await session.scalar(select(GpsDevice.id).where(GpsDevice.device_id == device_id)):
        raise err(409, "DEVICE_EXISTS", "This device is already registered")
    taken = await session.scalar(select(Bus.id).where(Bus.gps_device_id == device_id))
    if taken and taken != body.bus_id:
        raise err(409, "DEVICE_EXISTS", "This device is already on another bus")
    d = GpsDevice(device_id=device_id, label=(body.label or "").strip() or None, created_by=actor.id)
    session.add(d)
    await session.flush()
    bus = await _attach_bus(session, d, body.bus_id)
    await write_audit(session, actor_id=actor.id, action="gps_device_added", area="lines", target=str(d.id),
                      detail=f"{device_id} → {bus.plate_number if bus else ''}")
    await session.commit()
    return {**_device_out(d, bus), "credentials": await _secret_out(session, d)}


@router.patch("/admin/gps-devices/{gps_device_id}", dependencies=[csrf])
async def patch_gps_device(gps_device_id: uuid.UUID, body: GpsDevicePatch, session: AsyncSession = Depends(get_db_session),
                           actor: Account = Depends(transport_only)):
    d = await session.get(GpsDevice, gps_device_id)
    if not d:
        raise err(404, "DEVICE_NOT_FOUND")
    data = body.model_dump(exclude_unset=True)
    bus = await session.get(Bus, d.bus_id) if d.bus_id else None
    if "bus_id" in data:
        bus = await _attach_bus(session, d, data["bus_id"])
    if "label" in data:
        d.label = (data["label"] or "").strip() or None
    if "is_active" in data and data["is_active"] is not None:
        d.is_active = bool(data["is_active"])
        if bus and not d.is_active and bus.gps_device_id == d.device_id:
            bus.gps_device_id = None
        elif bus and d.is_active:
            bus.gps_device_id = d.device_id
    await write_audit(session, actor_id=actor.id, action="gps_device_updated", area="lines", target=str(d.id),
                      detail=d.device_id)
    await session.commit()
    return _device_out(d, bus)


@router.post("/admin/gps-devices/{gps_device_id}/new-secret", dependencies=[csrf])
async def post_gps_device_secret(gps_device_id: uuid.UUID, session: AsyncSession = Depends(get_db_session),
                                 actor: Account = Depends(transport_only)):
    """A new secret for the device; the old one stops working at once."""
    d = await session.get(GpsDevice, gps_device_id)
    if not d:
        raise err(404, "DEVICE_NOT_FOUND")
    d.key_version += 1
    await write_audit(session, actor_id=actor.id, action="gps_device_updated", area="lines", target=str(d.id),
                      detail=f"{d.device_id}: new secret")
    await session.commit()
    return await _secret_out(session, d)
