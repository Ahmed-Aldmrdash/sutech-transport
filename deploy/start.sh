#!/bin/sh
# Start the test deployment: AI assistant in the background, then the backend in front.
set -e

# Hosts that hand over a plain postgres:// URL (Render's DATABASE_URL): use the async driver.
if [ -z "$SUTECH_DATABASE_URL" ] && [ -n "$DATABASE_URL" ]; then
  export SUTECH_DATABASE_URL="postgresql+asyncpg://${DATABASE_URL#*://}"
fi
# Supabase pooler: find the right cluster host (aws-N) before anything connects.
if [ -n "$SUTECH_DATABASE_URL" ]; then
  SUTECH_DATABASE_URL="$(python /app/deploy/pick_db_url.py)"
  export SUTECH_DATABASE_URL
fi
# One shared secret between the backend and the assistant.
export SUTECH_AI_INTERNAL_API_KEY="${SUTECH_AI_INTERNAL_API_KEY:-$INTERNAL_API_KEY}"
export INTERNAL_API_KEY="${INTERNAL_API_KEY:-$SUTECH_AI_INTERNAL_API_KEY}"

# 1) AI assistant on 127.0.0.1:8001 (only the backend talks to it). Its search index is built
#    from the knowledge files with the Gemini key, then kept in the database: a restart reuses it,
#    so deploys don't spend the key's daily embedding quota (free tier: 1000 requests a day).
(
  cd /app/assistant
  if [ -n "$GEMINI_API_KEY" ]; then
    if ! python /app/deploy/ai_index_cache.py load; then
      if python build_index.py; then
        python /app/deploy/ai_index_cache.py save || true
      else
        echo "[start] AI index build failed: the assistant will answer 503"
      fi
    fi
  else
    echo "[start] GEMINI_API_KEY is not set: the assistant will answer 503"
  fi
  exec uvicorn app:app --host 127.0.0.1 --port 8001
) &

# 2) Backend: database tables, demo data on an empty database, then the API.
cd /app/backend
python -m alembic upgrade head
if [ "$SUTECH_DEMO_LOGIN" = "true" ]; then
  python /app/deploy/seed_if_empty.py
fi
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*'
