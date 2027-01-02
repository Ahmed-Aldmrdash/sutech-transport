# Hugging Face Space (Docker SDK) for the shared TEST deployment: backend + AI assistant, and a
# local Postgres as a fallback when the Space can't reach the external database.
# Copy this file as "Dockerfile" into the Space, next to deploy/hf/README.md. It downloads the
# code from GitHub at build time, so "Factory rebuild" in the Space picks up new commits.
# Every secret comes from the Space's "Variables and secrets". Never bake keys into the image.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UPLOAD_DIR=/app/backend/uploads \
    PORT=7860

RUN apt-get update \
    && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 \
       fonts-dejavu-core postgresql \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /usr/lib/postgresql/*/bin /usr/lib/postgresql/bin \
    && useradd -m -u 1000 user

ARG REPO=Ahmed-Aldmrdash/sutech-transport
ARG REF=claude/project-thread-lljnfw
ADD https://codeload.github.com/${REPO}/tar.gz/refs/heads/${REF} /tmp/src.tgz
RUN mkdir /src && tar -xzf /tmp/src.tgz -C /src --strip-components=1 && rm /tmp/src.tgz \
    && mkdir -p /app/deploy \
    && cp -r /src/mohamed-ali/backend /app/backend \
    && cp -r /src/assistant /app/assistant \
    && cp /src/deploy/start.sh /src/deploy/seed_if_empty.py /src/deploy/pick_db_url.py /src/deploy/hf/start-hf.sh /src/deploy/hf/db_backup.py /app/deploy/ \
    && rm -rf /src /app/backend/.env /app/assistant/.env /app/assistant/data/index.npz \
    && pip install -r /app/backend/requirements.txt -r /app/assistant/requirements.txt huggingface_hub \
    && chmod +x /app/deploy/*.sh \
    && mkdir -p /app/backend/uploads \
    && chown -R user:user /app

USER user
ENV PATH="/usr/lib/postgresql/bin:$PATH"
WORKDIR /app
EXPOSE 7860
CMD ["/app/deploy/start-hf.sh"]
