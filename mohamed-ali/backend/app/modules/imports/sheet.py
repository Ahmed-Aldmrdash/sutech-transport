"""Read an uploaded .xlsx or .csv into plain rows keyed by our column names.

Headers may be Arabic or English, in any order and letter case; a column the sheet leaves out
is simply empty. The first row holding a known header is the header row, so a title line above
it is fine.
"""
from __future__ import annotations

import base64
import binascii
import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Iterable

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000

XLSX_TYPES = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/octet-stream",
    "",
}
CSV_TYPES = {"text/csv", "application/csv", "application/vnd.ms-excel", "text/plain"}


class SheetError(ValueError):
    """The file itself can't be read (wrong type, too big, no header row)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class SheetRow:
    number: int  # the row number as the person sees it in Excel
    values: dict[str, str]


def _norm(text: Any) -> str:
    s = str(text or "").strip().lower()
    s = re.sub(r"[\s_\-./()]+", " ", s)
    # Arabic letter forms people type interchangeably.
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي")
    return s.strip()


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def decode_upload(data_base64: str) -> bytes:
    try:
        raw = base64.b64decode(data_base64, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise SheetError("FILE_UNREADABLE", "The file could not be read") from exc
    if not raw:
        raise SheetError("FILE_EMPTY", "The file is empty")
    if len(raw) > MAX_BYTES:
        raise SheetError("FILE_TOO_LARGE", "The file is larger than 5 MB")
    return raw


def _raw_rows(file_name: str, content_type: str, raw: bytes) -> Iterable[list[Any]]:
    name = (file_name or "").lower()
    is_xlsx = raw[:2] == b"PK"  # every .xlsx is a zip
    if name.endswith(".xls") and not is_xlsx:
        raise SheetError("FILE_TYPE", "Save the sheet as .xlsx (Excel Workbook) and upload it again")
    if is_xlsx:
        from openpyxl import load_workbook

        try:
            wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        except Exception as exc:  # openpyxl raises many types for a broken file
            raise SheetError("FILE_UNREADABLE", "The Excel file could not be read") from exc
        ws = wb.worksheets[0]
        for row in ws.iter_rows(values_only=True):
            yield list(row)
        wb.close()
        return
    if name.endswith(".csv") or content_type in CSV_TYPES:
        text = None
        for enc in ("utf-8-sig", "cp1256", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        yield from csv.reader(io.StringIO(text or ""))
        return
    raise SheetError("FILE_TYPE", "Upload an Excel (.xlsx) or CSV file")


def read_sheet(file_name: str, content_type: str, data_base64: str, aliases: dict[str, tuple[str, ...]],
               required: Iterable[str]) -> list[SheetRow]:
    """Rows with our column names; raises SheetError when no header row names the required columns."""
    raw = decode_upload(data_base64)
    lookup = {_norm(a): key for key, names in aliases.items() for a in (key, *names)}
    required = set(required)
    columns: dict[int, str] | None = None
    rows: list[SheetRow] = []
    for idx, values in enumerate(_raw_rows(file_name, content_type, raw), start=1):
        if columns is None:
            found = {i: lookup[_norm(v)] for i, v in enumerate(values) if _norm(v) in lookup}
            if required <= set(found.values()):
                columns = found
            elif idx >= 10:
                break
            continue
        cells = {key: _cell(values[i]) if i < len(values) else "" for i, key in columns.items()}
        if not any(cells.values()):
            continue
        rows.append(SheetRow(number=idx, values=cells))
        if len(rows) > MAX_ROWS:
            raise SheetError("TOO_MANY_ROWS", f"A sheet can hold up to {MAX_ROWS} rows")
    if columns is None:
        raise SheetError("HEADER_NOT_FOUND", "The sheet has no header row with the required columns: " + ", ".join(sorted(required)))
    if not rows:
        raise SheetError("NO_ROWS", "The sheet has a header row but no data")
    return rows


def template_xlsx(title: str, headers: list[tuple[str, str]], example: list[str], notes: list[str]) -> bytes:
    """A ready-to-fill workbook: bilingual header row, one example row, and a notes sheet."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.sheet_view.rightToLeft = False
    ws.append([f"{en} | {ar}" for en, ar in headers])
    ws.append(example)
    fill = PatternFill("solid", fgColor="58286E")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = fill
        c.alignment = Alignment(horizontal="center")
    for i, (en, ar) in enumerate(headers, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = max(16, len(en) + len(ar) + 6)
    # Keep IDs and phone numbers as text so Excel doesn't drop the leading zero.
    for col in range(1, len(headers) + 1):
        for row in range(2, 2001):
            ws.cell(row, col).number_format = "@"
    ws.freeze_panes = "A2"
    info = wb.create_sheet("Notes | ملاحظات")
    for line in notes:
        info.append([line])
    info.column_dimensions["A"].width = 110
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def header_aliases(headers: list[tuple[str, str]], extra: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for en, ar in headers:
        out[en] = (ar, f"{en} | {ar}", *extra.get(en, ()))
    return out
