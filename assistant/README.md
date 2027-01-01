# SUTech Transport AI assistant

The chat assistant that answers students' questions about the university buses: lines, stops,
times, prices, booking, refunds and the rules. Built by the **Data & AI team**
([**Omar Ahmed Ramadan**](https://github.com/OmarAhmedRamadan07), **Abanoub Reda**).

It answers only from the university's own transport information, so it does not make things up:

1. `data/knowledge.md` holds the official transport information (routes, times, prices, rules).
2. It is split into small pieces in `data/chunks.jsonl`.
3. `build_index.py` turns every piece into a vector with Gemini embeddings (`data/index.npz`).
4. For each question, the closest pieces are found with NumPy and given to a Gemini model,
   which writes the answer in the student's language (Arabic, Egyptian Arabic or English).

```mermaid
flowchart LR
    Q[Student question] --> E[Embed question]
    E --> S[Find closest pieces<br/>NumPy cosine search]
    K[(knowledge.md → chunks → index.npz)] --> S
    S --> G[Gemini writes the answer<br/>from those pieces only]
    G --> A[Answer]
```

## Run it

Needs Python 3.12+ and a Gemini API key.

```bash
cd assistant
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # put your GEMINI_API_KEY in .env
python check_kb_sync.py          # verify knowledge.md and chunks.jsonl match (--sync propagates route time edits)
python build_index.py            # once, and again whenever the knowledge changes
python search.py                 # chat in the terminal (--debug shows the pieces found)
uvicorn app:app --reload --port 8001   # the server (port 8000 is the main backend). For the local chat page at
                                 # http://127.0.0.1:8001 set ALLOW_NO_KEY=1 in .env, otherwise /chat needs X-Internal-API-Key
```

`python search.py --models` lists the Gemini models your key can use. `python test_bot.py` runs
the 106-question evaluation set (100 standalone + 6 multi-turn follow-up questions) and writes `results.csv`.

## Files

| File | What it does |
| --- | --- |
| `app.py` | FastAPI server: `POST /chat`, `POST /reload`, `GET /health`, and the chat page at `/` |
| `chat.html` | A simple chat page to try the assistant in the browser (10-turn / 5-question history) |
| `search.py` | Retrieval + answer + caching, also a terminal chat |
| `check_kb_sync.py` | Verifies (and `--sync` updates) `knowledge.md` ↔ `chunks.jsonl` stop-by-stop |
| `build_index.py` | Verifies KB sync, then builds the vector index |
| `common.py` | Shared settings and bounded-timeout embedding call |
| `test_bot.py` | 106 evaluation questions (100 standalone + 6 follow-up) and `results.csv` |
| `data/` | The knowledge base and its pieces |

The API key lives only in `.env`, which is never committed.
