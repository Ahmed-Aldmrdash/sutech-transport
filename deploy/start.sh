#!/bin/sh
# Start the test deployment: AI assistant in the background, then the backend in front.
set -e

# 1) AI assistant on 127.0.0.1:8001 (only the backend talks to it). Its search index is built
#    from the knowledge files with the Gemini key, so it is rebuilt at each start.
(
  cd /app/assistant
  if [ -n "$GEMINI_API_KEY" ]; then
    python build_index.py || echo "[start] AI index build failed: the assistant will answer 503"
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
