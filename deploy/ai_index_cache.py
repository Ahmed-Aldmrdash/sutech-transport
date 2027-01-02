"""Keep the assistant's search index in the database so a restart doesn't rebuild it.

Building the index embeds every knowledge chunk with Gemini (about 100 requests). The free tier
allows 1000 embedding requests a day, so rebuilding on every deploy used the quota up and the
assistant then answered 503 for the rest of the day. The index only changes when chunks.jsonl or
the embedding model changes, so it is saved once under a key made from those and reused.

    python ai_index_cache.py load   # exit 0 when a cached index was written to data/index.npz
    python ai_index_cache.py save   # store data/index.npz for the current chunks

Uses the backend's stored_files table. Any database problem only prints a warning: the start
script then builds the index as before.
"""
import asyncio
import hashlib
import os
import sys
from pathlib import Path

import asyncpg

ASSISTANT = Path("/app/assistant")
CHUNKS = ASSISTANT / "data" / "chunks.jsonl"
INDEX = ASSISTANT / "data" / "index.npz"
MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001").strip() or "gemini-embedding-001"


def cache_key() -> str:
    digest = hashlib.sha256(CHUNKS.read_bytes() + f"|{MODEL}|768".encode()).hexdigest()
    return f"ai-index-{digest[:40]}"


async def connect() -> asyncpg.Connection:
    url = os.environ["SUTECH_DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1)
    return await asyncpg.connect(url, timeout=15)


async def load() -> bool:
    conn = await connect()
    try:
        data = await conn.fetchval("SELECT data FROM stored_files WHERE storage_key = $1", cache_key())
    finally:
        await conn.close()
    if data is None:
        return False
    INDEX.write_bytes(data)
    return True


async def save() -> None:
    conn = await connect()
    try:
        await conn.execute(
            "INSERT INTO stored_files (storage_key, content_type, data, created_at) "
            "VALUES ($1, 'application/octet-stream', $2, now()) "
            "ON CONFLICT (storage_key) DO UPDATE SET data = EXCLUDED.data, created_at = now()",
            cache_key(),
            INDEX.read_bytes(),
        )
    finally:
        await conn.close()


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in {"load", "save"}:
        print("usage: ai_index_cache.py load|save", file=sys.stderr)
        return 2
    if not os.getenv("SUTECH_DATABASE_URL"):
        return 1
    try:
        if sys.argv[1] == "load":
            if asyncio.run(load()):
                print(f"[ai-index] loaded the cached index ({cache_key()})")
                return 0
            print("[ai-index] no cached index for the current knowledge; building it")
            return 1
        asyncio.run(save())
        print(f"[ai-index] saved the index to the database ({cache_key()})")
        return 0
    except Exception as exc:  # noqa: BLE001 - the cache is optional
        print(f"[ai-index] cache {sys.argv[1]} skipped: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
