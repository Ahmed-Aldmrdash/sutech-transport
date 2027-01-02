"""Load the demo data once: only when the database has no accounts yet.

A restart must not reseed, or it would undo what the testers did (bookings, payments, requests).
To start over, empty the database and restart.
"""
import asyncio
import sys

sys.path.insert(0, "/app/backend")

from sqlalchemy import func, select  # noqa: E402

from app.db.session import SessionFactory, engine  # noqa: E402
from app.modules.auth.models import Account  # noqa: E402


async def accounts() -> int:
    async with SessionFactory() as session:
        count = await session.scalar(select(func.count()).select_from(Account))
    await engine.dispose()
    return int(count or 0)


if __name__ == "__main__":
    if asyncio.run(accounts()):
        print("[seed] accounts exist: demo data not reloaded")
    else:
        from scripts import seed_demo

        print("[seed] empty database: loading the demo data")
        asyncio.run(seed_demo.main())
