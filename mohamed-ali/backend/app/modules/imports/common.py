"""Checks shared by the student and driver imports."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional

PHONE_RE = re.compile(r"^01[0125]\d{8}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def digits(value: str) -> str:
    return re.sub(r"\D", "", (value or "").translate(ARABIC_DIGITS))


def phone(value: str) -> Optional[str]:
    """An Egyptian mobile as 01XXXXXXXXX; accepts +20, spaces, and a leading zero Excel dropped."""
    d = digits(value)
    if d.startswith("0020"):
        d = d[4:]
    elif d.startswith("20") and len(d) == 12:
        d = d[2:]
    if len(d) == 10 and d.startswith("1"):
        d = "0" + d
    return d if PHONE_RE.match(d) else None


def email(value: str) -> Optional[str]:
    v = (value or "").strip().lower()
    return v if EMAIL_RE.match(v) and len(v) <= 254 else None


def day(value: str) -> Optional[date]:
    v = (value or "").strip().translate(ARABIC_DIGITS)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


def text(value: str, limit: int) -> str:
    return re.sub(r"\s+", " ", (value or "").strip())[:limit]


def row_out(number: int, key: str, name: str, action: str, errors: list[str], changes: Optional[list[str]] = None) -> dict:
    return {"row": number, "key": key, "name": name, "action": action, "errors": errors, "changes": changes or []}


def summary(rows: list[dict]) -> dict:
    out = {"total": len(rows), "create": 0, "update": 0, "unchanged": 0, "error": 0}
    for r in rows:
        out[r["action"]] += 1
    return out
