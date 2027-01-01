"""Shared helpers: load the API key, call Gemini embeddings within a bounded timeout budget."""
import os
import time
from pathlib import Path

import numpy as np
from dotenv import load_dotenv
from google import genai
from google.genai import types

HERE = Path(__file__).parent
DATA = HERE / "data"
CHUNKS_FILE = DATA / "chunks.jsonl"
INDEX_FILE = DATA / "index.npz"

load_dotenv(HERE / ".env")

API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001").strip() or "gemini-embedding-001"
DIM = 768  # smaller vectors, plenty for ~50 chunks

# Per-call HTTP timeout (milliseconds in google-genai HttpOptions) so a hung socket never blocks >12s.
HTTP_TIMEOUT_MS = 12_000
# Online query retries must stay short so embed() + generate_answer() together finish well under
# the backend's 25s timeout (static max sleep here = 2 + 4 = 6s).
QUERY_EMBED_RETRY_WAITS = (2, 4)
# Offline CLI indexing (build_index.py) is not behind the 25s HTTP gateway, so it can wait longer.
DOC_EMBED_RETRY_WAITS = (5, 10, 20)

_client = None


def is_transient_error(exc: Exception) -> bool:
    """True only for temporary rate-limit, server-overload, or network/timeout errors worth retrying."""
    if isinstance(exc, (OSError, TimeoutError)):
        return True
    msg = str(exc)
    upper = msg.upper()
    return any(
        token in upper
        for token in (
            "429",
            "RESOURCE_EXHAUSTED",
            "500",
            "502",
            "503",
            "504",
            "UNAVAILABLE",
            "DEADLINE_EXCEEDED",
            "TIMEOUT",
            "TIMED OUT",
        )
    )


def get_client():
    """The Gemini client, created on first use. A missing key must NOT stop the server from starting
    (/health reports it and /chat answers 503); it only fails when a Gemini call is really needed."""
    global _client
    key = API_KEY or os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is missing. Put it in assistant/.env (see .env.example).")
    if _client is None:
        _client = genai.Client(
            api_key=key,
            http_options=types.HttpOptions(timeout=HTTP_TIMEOUT_MS),
        )
    return _client


def embed(texts, task, deadline: float | None = None):
    """Return a (len(texts), DIM) array of unit-length vectors.

    task: "RETRIEVAL_DOCUMENT" for chunks, "RETRIEVAL_QUERY" for questions.
    deadline: optional time.monotonic() timestamp; retries stop early if remaining time is too short.
    """
    client = get_client()  # fail fast and clearly when the key is missing (no pointless retries)
    waits = QUERY_EMBED_RETRY_WAITS if task == "RETRIEVAL_QUERY" else DOC_EMBED_RETRY_WAITS
    max_attempts = len(waits) + 1
    last_error = None
    for attempt in range(max_attempts):
        try:
            res = client.models.embed_content(
                model=MODEL,
                contents=texts,
                config=types.EmbedContentConfig(task_type=task, output_dimensionality=DIM),
            )
            vecs = np.array([e.values for e in res.embeddings], dtype="float32")
            # vectors shorter than the model's full size are not normalized by the API
            vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
            return vecs
        except Exception as e:
            last_error = e
            if attempt < max_attempts - 1 and is_transient_error(e):
                wait = float(waits[attempt])
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 1.5:
                        break
                    wait = min(wait, remaining - 1.5)
                print(f"  embed failed ({type(e).__name__}); retrying in {wait:.1f}s...")
                time.sleep(wait)
                continue
            raise
    raise RuntimeError(f"Embedding failed after {max_attempts} tries. Last error: {last_error}")
