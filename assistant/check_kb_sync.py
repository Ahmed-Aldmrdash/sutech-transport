"""Strict section-by-section and stop-by-stop sync checker (and optional syncer)
between data/knowledge.md and data/chunks.jsonl.

Usage:
    python check_kb_sync.py          # verify every section and every route stop & time match
    python check_kb_sync.py --sync   # propagate route stop/time updates from knowledge.md into chunks.jsonl
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
KNOWLEDGE_FILE = DATA_DIR / "knowledge.md"
CHUNKS_FILE = DATA_DIR / "chunks.jsonl"

_SECTION_HDR_RE = re.compile(r"^##\s+(\d+)\.\s+(.+)$", re.M)
_ROUTE_HDR_RE = re.compile(r"^###\s+خط\s+([0-9]+(?:-[0-9]+)?)\s*:\s*(.+)$", re.M)
_STOP_BULLET_RE = re.compile(r"^-\s*(\d{2}:\d{2})\s+(.+?)\s*$")
_CAMPUS_BULLET_RE = re.compile(r"^-\s*جامعة السويدي\s+(\d{2}:\d{2})\s*$")

_AR_ROUTE_RE = re.compile(
    r"^(?P<prefix>.+?\(رقم الخط (?P<num>[0-9]+(?:-[0-9]+)?)\)\.\s*مواعيد ومحطات الركوب الصبح بالترتيب:\s*)"
    r"(?P<stops>.+?)"
    r"(?P<mid>\.\s*وبعد آخر محطة الباص بيوصل جامعة السويدي الساعة\s*)(?P<arrival>\d{2}:\d{2})"
    r"(?P<fee_prefix>\.\s*رسوم الاشتراك\s*)(?P<fee>[\d,]+)(?P<suffix>\s*جنيه للفصل الدراسي\.)$",
    re.S,
)
_EN_ROUTE_RE = re.compile(
    r"^(?P<prefix>.+?\(line number (?P<num>[0-9]+(?:-[0-9]+)?)\)\.\s*Morning pickup stops and times, in order:\s*)"
    r"(?P<stops>.+?)"
    r"(?P<mid>\.\s+After the last stop the bus reaches Elsewedy University at\s*)(?P<arrival>\d{2}:\d{2})"
    r"(?P<fee_prefix>\.\s+The subscription fee is EGP\s*)(?P<fee>[\d,]+)(?P<suffix>\s+per semester\.)$",
    re.S,
)
_STOP_ITEM_RE = re.compile(r"^(\d{2}:\d{2})\s+(.+)$")


@dataclass
class MdRoute:
    num: str
    title_ar: str
    stops: list[tuple[str, str]]  # [(HH:MM, ar_stop_name), ...]
    campus_arrival: str


def _split_sections(md_text: str) -> dict[int, str]:
    matches = list(_SECTION_HDR_RE.finditer(md_text))
    sections: dict[int, str] = {}
    for idx, m in enumerate(matches):
        sec_num = int(m.group(1))
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(md_text)
        sections[sec_num] = md_text[start:end]
    return sections


def parse_md_routes(sec9_text: str) -> tuple[list[MdRoute], list[str]]:
    errors: list[str] = []
    # cut off trailing non-route ## heading if present
    trailing_h2 = re.search(r"^##\s+(?!#)", sec9_text[10:], re.M)
    if trailing_h2:
        sec9_text = sec9_text[: 10 + trailing_h2.start()]

    matches = list(_ROUTE_HDR_RE.finditer(sec9_text))
    routes: list[MdRoute] = []
    for idx, m in enumerate(matches):
        num = m.group(1).strip()
        title_ar = m.group(2).strip()
        block_start = m.end()
        block_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(sec9_text)
        block = sec9_text[block_start:block_end]

        stops: list[tuple[str, str]] = []
        campus_arrival = ""
        for raw_line in block.splitlines():
            line = raw_line.strip()
            if not line or line == "---":
                continue
            mc = _CAMPUS_BULLET_RE.match(line)
            if mc:
                campus_arrival = mc.group(1)
                continue
            ms = _STOP_BULLET_RE.match(line)
            if ms:
                stops.append((ms.group(1), ms.group(2).strip()))
            elif line.startswith("-"):
                errors.append(f"Section 9 route {num}: unrecognized bullet format: {line!r}")

        if not stops:
            errors.append(f"Section 9 route {num}: has 0 pickup stops in knowledge.md")
        if not campus_arrival:
            errors.append(f"Section 9 route {num}: missing campus arrival bullet in knowledge.md")
        routes.append(MdRoute(num=num, title_ar=title_ar, stops=stops, campus_arrival=campus_arrival))
    return routes, errors


def _parse_chunk_stops(stops_blob: str, sep_pattern: str, label: str, errors: list[str]) -> list[tuple[str, str]]:
    parts = re.split(sep_pattern, stops_blob.strip())
    parsed: list[tuple[str, str]] = []
    for idx, part in enumerate(parts, 1):
        m = _STOP_ITEM_RE.match(part.strip())
        if not m:
            errors.append(f"{label}: stop #{idx} does not start with HH:MM: {part!r}")
        else:
            parsed.append((m.group(1), m.group(2).strip()))
    return parsed


def validate_kb(md_text: str | None = None, chunks: list[dict] | None = None) -> list[str]:
    """Return a list of sync error messages (empty list means knowledge.md and chunks.jsonl match 100%)."""
    if md_text is None:
        md_text = KNOWLEDGE_FILE.read_text(encoding="utf-8")
    if chunks is None:
        chunks = [json.loads(line) for line in CHUNKS_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]

    errors: list[str] = []
    by_id = {c["id"]: c for c in chunks}
    chunk_ids = sorted({c["chunk_id"] for c in chunks})

    # 1. Every chunk must have both .ar and .en versions
    for cid in chunk_ids:
        if f"{cid}.ar" not in by_id:
            errors.append(f"Missing Arabic chunk: {cid}.ar")
        if f"{cid}.en" not in by_id:
            errors.append(f"Missing English chunk: {cid}.en")

    sections = _split_sections(md_text)
    for expected_sec in range(1, 10):
        if expected_sec not in sections:
            errors.append(f"knowledge.md is missing section ## {expected_sec}.")
    if errors:
        return errors

    # 2. Per-section fact validation (Sections 1..8 against their dedicated chunks)
    def _require_in(section_num: int, cids: list[str], tokens: list[str], desc: str) -> None:
        sec_txt = sections[section_num]
        for tok in tokens:
            if tok not in sec_txt:
                errors.append(f"Section {section_num} ({desc}) missing {tok!r} in knowledge.md")
            for cid in cids:
                for lang in ("ar", "en"):
                    ctxt = by_id.get(f"{cid}.{lang}", {}).get("text", "")
                    if tok.lower() not in ctxt.lower():
                        errors.append(f"Chunk {cid}.{lang} ({desc}) missing {tok!r} present in Section {section_num}")

    # Extract semester & annual fees directly from Section 1
    sec1_fees = re.findall(r"\b\d{2},\d{3}\b", sections[1])
    if len(sec1_fees) < 2:
        errors.append("Section 1: expected semester and annual fees (e.g. 15,000 and 30,000)")
    else:
        semester_fee, annual_fee = sec1_fees[0], sec1_fees[1]
        _require_in(1, ["reg-fees"], [semester_fee, annual_fee, "2026/2027"], "fees")
        _require_in(5, ["refund-special"], [semester_fee, annual_fee], "refund policy fees")
    semester_fee = sec1_fees[0] if sec1_fees else "15,000"

    _require_in(2, ["reg-payment-methods"], ["A045", "A039"], "payment offices")
    _require_in(2, ["reg-receipt"], ["finance@sut.edu.eg", "transportation@sut.edu.eg"], "receipt emails")
    _require_in(
        3,
        ["reg-bank"],
        ["0013071554203502020", "EG080003000130715542035020200", "NBEGEGCXXXX"],
        "bank details",
    )
    _require_in(
        4,
        ["reg-contact"],
        ["transportation@sut.edu.eg", "01040772030", "A039", "A045", "15755", "info@sut.edu.eg"],
        "contacts",
    )
    _require_in(5, ["refund-process"], ["3", "45", "finance@sut.edu.eg", "transportation@sut.edu.eg"], "refund process")

    # Section 5 refund schedule table row-by-row check
    table_rows = [
        line.strip()
        for line in sections[5].splitlines()
        if line.strip().startswith("|") and "%" in line
    ]
    if len(table_rows) != 3:
        errors.append(f"Section 5: expected 3 refund schedule rows in markdown table, found {len(table_rows)}")
    for idx, row in enumerate(table_rows, 1):
        cols = [c.strip() for c in row.strip("|").split("|")]
        row_nums = re.findall(r"\d+%?", " ".join(cols))
        for tok in row_nums:
            if tok == "2026":
                continue
            for lang in ("ar", "en"):
                sched_txt = by_id["refund-schedule." + lang]["text"]
                if tok not in sched_txt:
                    errors.append(f"Section 5 refund row #{idx}: value {tok!r} missing from refund-schedule.{lang}")

    # Section 6 conduct rules 1..18 coverage
    md_rules = {int(m.group(1)) for m in re.finditer(r"^(\d+)\.\s+", sections[6], re.M)}
    for lang in ("ar", "en"):
        chunk_clauses = set()
        for c in chunks:
            if c["doc"] == "bus-conduct" and c["lang"] == lang:
                chunk_clauses.update(c.get("clauses", []))
        if md_rules != chunk_clauses:
            errors.append(f"Section 6 conduct rules {sorted(md_rules)} != {lang} chunk clauses {sorted(chunk_clauses)}")

    # Section 7 seating capacities & Section 8 app numbers
    _require_in(7, ["seating"], ["14", "22", "28", "50"], "bus seating capacities")
    _require_in(8, ["app-booking"], ["24", "5", "A045"], "app booking rules")
    _require_in(8, ["app-schedule"], ["08:30", "16:30", "12:00", "20:00"], "app schedule window")
    _require_in(8, ["app-card"], ["30"], "QR rotation seconds")
    _require_in(8, ["app-absence"], ["7"], "absence notice days")
    _require_in(8, ["app-tracking"], ["5", "GPS"], "GPS tracking")

    # 3. Section 9 — strict route-by-route, stop-by-stop, time-by-time verification
    md_routes, parse_errs = parse_md_routes(sections[9])
    errors.extend(parse_errs)

    hdr_counts = re.search(r"\((\d+)\s*مسار.*?و\s*(\d+)\s*محطة\)", sections[9])
    total_md_stops = sum(len(r.stops) for r in md_routes)
    if hdr_counts:
        claimed_routes, claimed_stops = int(hdr_counts.group(1)), int(hdr_counts.group(2))
        if len(md_routes) != claimed_routes:
            errors.append(f"Section 9 header claims {claimed_routes} routes, parsed {len(md_routes)}")
        if total_md_stops != claimed_stops:
            errors.append(f"Section 9 header claims {claimed_stops} stops, parsed {total_md_stops}")

    md_by_num = {r.num: r for r in md_routes}
    chunk_route_nums = sorted(
        {c["chunk_id"].removeprefix("route-") for c in chunks if c["doc"] == "bus-routes" and c["chunk_id"].startswith("route-")},
        key=lambda x: [int(p) for p in x.split("-")],
    )
    if set(md_by_num) != set(chunk_route_nums):
        missing_in_chunks = sorted(set(md_by_num) - set(chunk_route_nums))
        extra_in_chunks = sorted(set(chunk_route_nums) - set(md_by_num))
        if missing_in_chunks:
            errors.append(f"Routes in knowledge.md but missing in chunks.jsonl: {missing_in_chunks}")
        if extra_in_chunks:
            errors.append(f"Routes in chunks.jsonl but missing in knowledge.md: {extra_in_chunks}")

    for r in md_routes:
        cid = f"route-{r.num}"
        if f"{cid}.ar" not in by_id or f"{cid}.en" not in by_id:
            continue

        # --- Arabic route chunk ---
        ar_text = by_id[f"{cid}.ar"]["text"]
        mar = _AR_ROUTE_RE.match(ar_text)
        if not mar:
            errors.append(f"{cid}.ar does not match expected route template")
        else:
            if mar.group("num") != r.num:
                errors.append(f"{cid}.ar route number {mar.group('num')!r} != {r.num!r}")
            if mar.group("arrival") != r.campus_arrival:
                errors.append(f"{cid}.ar campus arrival {mar.group('arrival')} != knowledge.md {r.campus_arrival}")
            if mar.group("fee") != semester_fee:
                errors.append(f"{cid}.ar fee {mar.group('fee')} != Section 1 fee {semester_fee}")
            ar_stops = _parse_chunk_stops(mar.group("stops"), r"،\s*(?=\d{2}:\d{2}\s)", f"{cid}.ar", errors)
            if len(ar_stops) != len(r.stops):
                errors.append(f"{cid}.ar has {len(ar_stops)} stops, but knowledge.md has {len(r.stops)} stops")
            for s_idx, ((md_t, md_name), (ar_t, ar_name)) in enumerate(zip(r.stops, ar_stops), 1):
                if ar_t != md_t or ar_name != md_name:
                    errors.append(
                        f"{cid}.ar stop #{s_idx} mismatch: knowledge.md has '{md_t} {md_name}' "
                        f"!= chunks.jsonl '{ar_t} {ar_name}'"
                    )

        # --- English route chunk ---
        en_text = by_id[f"{cid}.en"]["text"]
        men = _EN_ROUTE_RE.match(en_text)
        if not men:
            errors.append(f"{cid}.en does not match expected route template")
        else:
            if men.group("num") != r.num:
                errors.append(f"{cid}.en line number {men.group('num')!r} != {r.num!r}")
            if men.group("arrival") != r.campus_arrival:
                errors.append(f"{cid}.en campus arrival {men.group('arrival')} != knowledge.md {r.campus_arrival}")
            if men.group("fee") != semester_fee:
                errors.append(f"{cid}.en fee {men.group('fee')} != Section 1 fee {semester_fee}")
            en_stops = _parse_chunk_stops(men.group("stops"), r",\s*(?=\d{2}:\d{2}\s)", f"{cid}.en", errors)
            if len(en_stops) != len(r.stops):
                errors.append(f"{cid}.en has {len(en_stops)} stops, but knowledge.md has {len(r.stops)} stops")
            for s_idx, ((md_t, md_name), (en_t, en_name)) in enumerate(zip(r.stops, en_stops), 1):
                if en_t != md_t:
                    errors.append(
                        f"{cid}.en stop #{s_idx} ('{en_name}' / '{md_name}') time mismatch: "
                        f"knowledge.md has {md_t} != chunks.jsonl {en_t}"
                    )

    # Check routes-overview counts & route numbers
    for lang in ("ar", "en"):
        ov = by_id.get(f"routes-overview.{lang}", {}).get("text", "")
        if str(len(md_routes)) not in ov or str(total_md_stops) not in ov:
            errors.append(
                f"routes-overview.{lang} does not match total counts ({len(md_routes)} routes, {total_md_stops} stops)"
            )
        for r in md_routes:
            if not re.search(rf"(?<![0-9-]){re.escape(r.num)}(?![0-9-])", ov):
                errors.append(f"routes-overview.{lang} missing route number {r.num}")

    return errors


def sync_routes_from_knowledge(
    knowledge_path: Path = KNOWLEDGE_FILE,
    chunks_path: Path = CHUNKS_FILE,
) -> int:
    """Propagate route stops, pickup times, campus arrival, and semester fee from knowledge.md into chunks.jsonl.

    Returns the number of updated chunk records. Raises ValueError if a route adds/removes stops without
    corresponding English stop names in chunks.jsonl.
    """
    md_text = knowledge_path.read_text(encoding="utf-8")
    sections = _split_sections(md_text)
    sec1_fees = re.findall(r"\b\d{2},\d{3}\b", sections[1])
    semester_fee = sec1_fees[0] if sec1_fees else "15,000"

    md_routes, parse_errs = parse_md_routes(sections[9])
    if parse_errs:
        raise ValueError("Cannot sync due to knowledge.md parse errors:\n" + "\n".join(parse_errs))
    md_by_num = {r.num: r for r in md_routes}

    chunks = [json.loads(line) for line in chunks_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    updated = 0

    for c in chunks:
        cid = c["chunk_id"]
        if c["doc"] != "bus-routes" or not cid.startswith("route-"):
            continue
        num = cid.removeprefix("route-")
        r = md_by_num.get(num)
        if r is None:
            continue

        if c["lang"] == "ar":
            mar = _AR_ROUTE_RE.match(c["text"])
            if not mar:
                raise ValueError(f"{c['id']} does not match Arabic route template")
            ar_stops_str = "، ".join(f"{t} {name}" for t, name in r.stops)
            new_text = (
                f"{mar.group('prefix')}{ar_stops_str}"
                f"{mar.group('mid')}{r.campus_arrival}"
                f"{mar.group('fee_prefix')}{semester_fee}{mar.group('suffix')}"
            )
        else:
            men = _EN_ROUTE_RE.match(c["text"])
            if not men:
                raise ValueError(f"{c['id']} does not match English route template")
            errs: list[str] = []
            en_stops = _parse_chunk_stops(men.group("stops"), r",\s*(?=\d{2}:\d{2}\s)", c["id"], errs)
            if errs or len(en_stops) != len(r.stops):
                raise ValueError(
                    f"{c['id']} has {len(en_stops)} English stops while knowledge.md has {len(r.stops)}; "
                    "update English stop names in chunks.jsonl when adding or removing stops."
                )
            en_stops_str = ", ".join(f"{md_t} {en_name}" for (md_t, _), (_, en_name) in zip(r.stops, en_stops))
            new_text = (
                f"{men.group('prefix')}{en_stops_str}"
                f"{men.group('mid')}{r.campus_arrival}"
                f"{men.group('fee_prefix')}{semester_fee}{men.group('suffix')}"
            )

        if new_text != c["text"]:
            c["text"] = new_text
            updated += 1

    if updated:
        chunks_path.write_text(
            "\n".join(json.dumps(c, ensure_ascii=False) for c in chunks) + "\n",
            encoding="utf-8",
        )
    return updated


def main() -> int:
    if "--sync" in sys.argv[1:]:
        try:
            changed = sync_routes_from_knowledge()
            print(f"Synced {changed} route chunk(s) from knowledge.md into chunks.jsonl.")
        except ValueError as e:
            print(f"KB SYNC ERROR: {e}")
            return 1

    md_text = KNOWLEDGE_FILE.read_text(encoding="utf-8")
    chunks = [json.loads(line) for line in CHUNKS_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    errors = validate_kb(md_text, chunks)
    if errors:
        print(f"KB SYNC FAILED ({len(errors)} issue(s)):")
        for err in errors:
            print("  -", err)
        return 1

    sections = _split_sections(md_text)
    md_routes, _ = parse_md_routes(sections[9])
    total_stops = sum(len(r.stops) for r in md_routes)
    chunk_ids = {c["chunk_id"] for c in chunks}
    print(
        f"KB SYNC OK: {len(chunks)} bilingual entries ({len(chunk_ids)} chunks, "
        f"{len(md_routes)} bus routes, {total_stops} stops) verified section-by-section and stop-by-stop."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
