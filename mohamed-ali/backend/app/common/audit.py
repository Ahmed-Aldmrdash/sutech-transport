from __future__ import annotations
from uuid import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from app.modules.reports.models import AuditLog

async def write_audit(
    session: AsyncSession, *, actor_id: UUID | None, action: str,
    area: str, target: str, detail: str = "", ip_address: str | None = None,
) -> AuditLog:
    try:
        entity_id = UUID(str(target))
    except (TypeError, ValueError):
        entity_id = None
    entry = AuditLog(
        actor_id=actor_id,
        action=action[:64],
        entity_name=area[:64],
        entity_id=entity_id,
        changes={"target": target, "detail": detail} if target or detail else None,
        ip_address=ip_address,
    )
    session.add(entry)
    await session.flush()
    return entry
