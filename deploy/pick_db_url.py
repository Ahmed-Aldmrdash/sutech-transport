"""Print a working database URL for SUTECH_DATABASE_URL.

Supabase's shared pooler host carries a cluster index (aws-0-…, aws-1-…) that can't be derived
from the region. When the given host is a Supabase pooler and the login answers "Tenant or user
not found", try the other cluster indexes and print the first that connects. Any other URL is
printed unchanged.
"""
import asyncio
import os
import re
import sys

import asyncpg

url = os.environ["SUTECH_DATABASE_URL"]
POOLER = re.compile(r"@aws-(\d)-([a-z0-9-]+)\.pooler\.supabase\.com")


async def works(candidate: str) -> bool:
    dsn = candidate.replace("postgresql+asyncpg://", "postgresql://", 1)
    try:
        conn = await asyncpg.connect(dsn, timeout=15)
    except Exception as exc:  # noqa: BLE001 - report and try the next host
        print(f"[db] {candidate.split('@')[-1]}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return False
    await conn.close()
    return True


async def main() -> str:
    match = POOLER.search(url)
    if not match:
        return url
    given = int(match.group(1))
    for index in [given] + [i for i in range(4) if i != given]:
        candidate = POOLER.sub(f"@aws-{index}-{match.group(2)}.pooler.supabase.com", url, count=1)
        if await works(candidate):
            return candidate
    return url


print(asyncio.run(main()))
