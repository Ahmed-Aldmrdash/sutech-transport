r"""SUTech Transport assistant API.

firstly write in terminal ->  open file Assistant -> 1- cd sutech-transport  2- cd assistant 

Then:
     
    Run the server in 3 steps in terminal : 1- .venv\Scripts\activate
                                2- uvicorn app:app --reload --port 8001
Then open:       3- http://127.0.0.1:8001        (chat page)
                  http://127.0.0.1:8001/docs   (API docs, try POST /chat)


All the thinking (prompt, retrieval, answer) lives in search.py. This file only receives the
request, checks the key, calls search.ask() and returns the result.
"""
import os
import secrets
import sys
import threading
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import search  # noqa: E402  (search.py also loads .env through common.py)

# The secret the backend sends in the X-Internal-API-Key header. /chat is closed without it, so nobody
# can spend the Gemini key. For local testing only, set ALLOW_NO_KEY=1 to skip the check.
INTERNAL_API_KEY = os.getenv("INTERNAL_API_KEY", "").strip()
ALLOW_NO_KEY = os.getenv("ALLOW_NO_KEY", "").strip() == "1"

QUESTION_MAX = 500  # characters, as in the frontend/backend agreement
HISTORY_MAX = 10    # sliding window of the last 5 Q&A pairs (10 messages)

app = FastAPI(title="SUTech Transport AI Chatbot")
_INDEX_LOCK = threading.Lock()

try:
    rows, vectors, ids = search.load_data()
except FileNotFoundError:
    rows, vectors, ids = {}, [], []


def _check_api_key(x_internal_api_key: str | None) -> None:
    if not ALLOW_NO_KEY:  # ALLOW_NO_KEY=1 is for local testing only: it skips the key check completely
        if not INTERNAL_API_KEY:
            raise HTTPException(status_code=503, detail="Server is not configured (INTERNAL_API_KEY is missing).")
        if not secrets.compare_digest(x_internal_api_key or "", INTERNAL_API_KEY):
            raise HTTPException(status_code=401, detail="Invalid or missing X-Internal-API-Key")


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=QUESTION_MAX)
    history: list[Turn] = Field(default_factory=list, max_length=HISTORY_MAX)
    # Filled by the backend from the logged-in student's own records (never from the request body of the
    # app). Shape: see search.format_student_data. Optional: without it the bot says it cannot see personal data.
    student_context: dict[str, Any] | None = None


class ChatResponse(BaseModel):
    answer: str
    sources: list[str]
    needs_office: bool
    # Same text as `answer`; kept for the backend module that still reads "response". Remove later.
    response: str


CHAT_PAGE = Path(__file__).parent / "chat.html"


@app.get("/", include_in_schema=False)
def home():
    """A simple chat page for testing in the browser."""
    return FileResponse(CHAT_PAGE) if CHAT_PAGE.exists() else {"status": "ok", "docs": "/docs"}


@app.get("/health")
def health():
    problems = []
    if not os.getenv("GEMINI_API_KEY", "").strip():
        problems.append("GEMINI_API_KEY is missing")
    if len(vectors) == 0:
        problems.append("index not loaded (run build_index.py)")
    if not INTERNAL_API_KEY and not ALLOW_NO_KEY:
        problems.append("INTERNAL_API_KEY is missing")
    return {
        "status": "ok" if not problems else "degraded",
        "problems": problems,
        "model": search.GEN_MODEL,
        "index_loaded": len(vectors) > 0,
    }


@app.post("/reload")
def reload_index(x_internal_api_key: str | None = Header(default=None)):
    """Hot-reload chunks and embeddings from disk and clear answer/embedding caches without restarting."""
    global rows, vectors, ids
    _check_api_key(x_internal_api_key)
    try:
        new_rows, new_vectors, new_ids = search.load_data()
    except FileNotFoundError:
        raise HTTPException(status_code=503, detail="Index not found. Run build_index.py first.")
    with _INDEX_LOCK:
        rows, vectors, ids = new_rows, new_vectors, new_ids
    search.clear_caches()
    return {"status": "reloaded", "chunks": len(rows), "vectors": len(ids)}


@app.post("/chat", response_model=ChatResponse)
def chat_endpoint(request: ChatRequest, x_internal_api_key: str | None = Header(default=None)):
    _check_api_key(x_internal_api_key)

    question = request.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="Question is empty")
    if not os.getenv("GEMINI_API_KEY", "").strip():
        raise HTTPException(status_code=503, detail="The assistant is not configured (GEMINI_API_KEY is missing).")
    with _INDEX_LOCK:
        cur_rows, cur_vectors, cur_ids = rows, vectors, ids
    if len(cur_vectors) == 0:
        raise HTTPException(status_code=503, detail="Index not found. Run build_index.py first.")

    try:
        result = search.ask(
            question,
            cur_rows,
            cur_vectors,
            cur_ids,
            history=[t.model_dump() for t in request.history],
            student_context=request.student_context,
        )
    except Exception as e:
        print(f"[chat error] {type(e).__name__}: {e}")  # details stay in the server log only
        raise HTTPException(status_code=503, detail="The assistant is not available right now.")

    return ChatResponse(
        answer=result["answer"],
        sources=result["sources"],
        needs_office=result["needs_office"],
        response=result["answer"],
    )
