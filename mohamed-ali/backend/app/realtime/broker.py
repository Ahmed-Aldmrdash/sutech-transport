"""Process-local authenticated WebSocket fan-out for live trip events."""
from __future__ import annotations
import asyncio
from collections import defaultdict
from typing import Any
from uuid import UUID
from fastapi import WebSocket
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.modules.operations.models import TripRider

_subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

async def publish_user_event(user_id: UUID | str, event: str, payload: dict[str, Any]) -> None:
    message = {"event": event, "data": payload}
    for queue in tuple(_subscribers.get(str(user_id), ())):
        try:
            queue.put_nowait(message)
        except asyncio.QueueFull:
            # Drop the oldest queued item so a slow browser does not block GPS ingestion.
            try:
                queue.get_nowait()
                queue.put_nowait(message)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                pass

async def publish_trip_event(session: AsyncSession, trip_id: UUID | str, event: str, payload: dict[str, Any], *, include_guardians: bool = False) -> None:
    try:
        trip_uuid = UUID(str(trip_id))
    except ValueError:
        return
    users = set((await session.scalars(select(TripRider.student_id).where(TripRider.trip_id == trip_uuid))).all())
    if include_guardians and users:
        from app.modules.subscriptions.router import GuardianStudentLink
        parents = (await session.scalars(select(GuardianStudentLink.guardian_account_id).where(
            GuardianStudentLink.student_account_id.in_(users)
        ))).all()
        users.update(parents)
    for user_id in users:
        await publish_user_event(user_id, event, payload)

async def websocket_stream(websocket: WebSocket, user_id: UUID) -> None:
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
    key = str(user_id)
    _subscribers[key].add(queue)
    await websocket.accept()
    try:
        while True:
            receive_task = asyncio.create_task(websocket.receive_text())
            event_task = asyncio.create_task(queue.get())
            done, pending = await asyncio.wait((receive_task, event_task), return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            if receive_task in done:
                message = receive_task.result()
                if message == "ping":
                    await websocket.send_json({"event": "pong", "data": {}})
            if event_task in done:
                await websocket.send_json(event_task.result())
    finally:
        _subscribers[key].discard(queue)
        if not _subscribers[key]:
            _subscribers.pop(key, None)
