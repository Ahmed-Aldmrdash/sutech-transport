"""Verify that data/knowledge.md and data/chunks.jsonl stay in sync.

Run after any edit to knowledge.md or chunks.jsonl (and before build_index.py):
    python check_kb_sync.py
"""
import json
import re
import sys
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
KNOWLEDGE_FILE = DATA_DIR / "knowledge.md"
CHUNKS_FILE = DATA_DIR / "chunks.jsonl"

TIME_RE = re.compile(r"\b\d{2}:\d{2}\b")
REQUIRED_TOKENS = [
    "15,000",
    "30,000",
    "08:30",
    "16:30",
    "A039",
    "A045",
    "01040772030",
    "transportation@sut.edu.eg",
]


def main() -> int:
    errors: list[str] = []
    md_text = KNOWLEDGE_FILE.read_text(encoding="utf-8")
    chunks = [json.loads(line) for line in CHUNKS_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]

    by_id = {c["id"]: c for c in chunks}
    chunk_ids = sorted({c["chunk_id"] for c in chunks})

    # 1. Every chunk must have both .ar and .en versions
    for cid in chunk_ids:
        if f"{cid}.ar" not in by_id:
            errors.append(f"Missing Arabic chunk: {cid}.ar")
        if f"{cid}.en" not in by_id:
            errors.append(f"Missing English chunk: {cid}.en")

    # 2. Required core facts must exist in both knowledge.md and chunks.jsonl
    all_chunks_text = "\n".join(c["text"] for c in chunks)
    for token in REQUIRED_TOKENS:
        if token not in md_text:
            errors.append(f"Missing token in knowledge.md: {token}")
        if token not in all_chunks_text:
            errors.append(f"Missing token in chunks.jsonl: {token}")

    # 3. Every bus route (25 routes) must exist in both knowledge.md and chunks.jsonl with matching times
    route_ids = sorted(
        {c["chunk_id"] for c in chunks if c["doc"] == "bus-routes" and c["chunk_id"].startswith("route-")},
        key=lambda x: [int(p) for p in x.split("-")[1:]],
    )
    if len(route_ids) != 25:
        errors.append(f"Expected 25 bus route chunks, found {len(route_ids)}")

    # Parse route lines in knowledge.md (lines containing '| **' in Section 9 table or route headings)
    for cid in route_ids:
        ar_chunk = by_id.get(f"{cid}.ar", {}).get("text", "")
        en_chunk = by_id.get(f"{cid}.en", {}).get("text", "")
        ar_times = TIME_RE.findall(ar_chunk)
        en_times = TIME_RE.findall(en_chunk)
        if ar_times != en_times:
            errors.append(f"Route {cid}: AR times {ar_times} != EN times {en_times}")
        # Verify route number appears in knowledge.md
        route_num = cid.removeprefix("route-")
        if route_num not in md_text:
            errors.append(f"Route {cid} (number {route_num}) not found in knowledge.md")
        # Verify every pickup time in the route chunk appears in knowledge.md
        for t in set(ar_times):
            if t not in md_text:
                errors.append(f"Route {cid}: time {t} in chunks.jsonl not found in knowledge.md")

    if errors:
        print(f"KB SYNC FAILED ({len(errors)} issue(s)):")
        for err in errors:
            print("  -", err)
        return 1

    print(
        f"KB SYNC OK: {len(chunks)} bilingual entries ({len(chunk_ids)} chunks, "
        f"{len(route_ids)} bus routes) match knowledge.md."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
