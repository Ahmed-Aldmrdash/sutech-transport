#!/bin/sh
# Hugging Face Space entry point: fill the test secrets, pick a database, then run start.sh.
set -e

# Internal secrets: the Space may set them; otherwise derive stable values from one seed so
# cards and QR codes stay valid across restarts. TEST deployment only.
SEED="${SUTECH_SECRET_SEED:-${SUTECH_DATABASE_URL}${GEMINI_API_KEY}}"
derive() { python -c 'import hashlib,sys; print(hashlib.sha256((sys.argv[1]+"|"+sys.argv[2]).encode()).hexdigest())' "$SEED" "$1"; }
export SUTECH_OTP_SECRET="${SUTECH_OTP_SECRET:-$(derive otp)}"
export SUTECH_QR_SIGNING_SECRET="${SUTECH_QR_SIGNING_SECRET:-$(derive qr)}"
export CARD_ED25519_PRIVATE_KEY="${CARD_ED25519_PRIVATE_KEY:-$(derive card)}"
export INTERNAL_API_KEY="${INTERNAL_API_KEY:-$(derive internal)}"

# External database if it answers; else a local Postgres (data resets when the Space restarts).
if [ -n "$SUTECH_DATABASE_URL" ]; then
  SUTECH_DATABASE_URL="$(python /app/deploy/pick_db_url.py)"
  if python - <<'PY'
import asyncio, os, asyncpg
async def main():
    dsn = os.environ["SUTECH_DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://", 1)
    conn = await asyncpg.connect(dsn, timeout=15)
    await conn.close()
asyncio.run(main())
PY
  then
    echo "[start-hf] using the external database"
  else
    echo "[start-hf] external database unreachable: using a local Postgres"
    SUTECH_DATABASE_URL=""
  fi
fi
if [ -z "$SUTECH_DATABASE_URL" ]; then
  PGDATA=/tmp/pgdata
  if [ ! -d "$PGDATA" ]; then
    initdb -D "$PGDATA" -U suway --auth=trust -E UTF8 --locale=C.UTF-8 >/dev/null
  fi
  pg_ctl -D "$PGDATA" -l /tmp/pg.log -o "-c listen_addresses=127.0.0.1 -k /tmp" -w start
  createdb -h 127.0.0.1 -U suway suway 2>/dev/null || true
  SUTECH_DATABASE_URL="postgresql+asyncpg://suway@127.0.0.1:5432/suway"
  # Keep the data across restarts in a private dataset (needs the HF_TOKEN secret).
  python /app/deploy/db_backup.py restore
  python /app/deploy/db_backup.py loop &
fi
export SUTECH_DATABASE_URL
export PORT="${PORT:-7860}"
exec /app/deploy/start.sh
