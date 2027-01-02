# One container for a shared TEST deployment: the FastAPI backend (public, $PORT) and the
# AI assistant (private, 127.0.0.1:8001). Build from the repository root:
#   docker build -f deploy/Dockerfile .
# Every secret comes from the host's environment variables. Never bake keys into the image.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UPLOAD_DIR=/app/backend/uploads

# WeasyPrint (PDF reports) needs Pango; fonts-dejavu gives it a font with Arabic glyphs.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY mohamed-ali/backend/requirements.txt backend/requirements.txt
COPY assistant/requirements.txt assistant/requirements.txt
RUN pip install -r backend/requirements.txt -r assistant/requirements.txt

COPY mohamed-ali/backend/ backend/
COPY assistant/ assistant/
COPY deploy/start.sh deploy/seed_if_empty.py deploy/pick_db_url.py deploy/ai_index_cache.py /app/deploy/
RUN rm -f backend/.env assistant/.env assistant/data/index.npz && chmod +x /app/deploy/start.sh

EXPOSE 8000
CMD ["/app/deploy/start.sh"]
