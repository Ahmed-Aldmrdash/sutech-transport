"""PDF report rendering for environments without WeasyPrint native libraries."""
from __future__ import annotations

import base64
import html
import io
import os
from pathlib import Path
from typing import Any, Literal

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.modules.reports.generators.formatting import format_cairo_timestamp, format_cell_for_export


def _font_name() -> str:
    if "SUReport" in pdfmetrics.getRegisteredFontNames():
        return "SUReport"
    candidates = (
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/Library/Fonts/Arial Unicode.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
    )
    for path in candidates:
        if path.is_file():
            pdfmetrics.registerFont(TTFont("SUReport", str(path)))
            return "SUReport"
    raise RuntimeError("PDF export requires an Arabic capable TrueType font")


def generate_fallback_pdf(*, title: str, columns: list, rows: list[dict[str, Any]], filters: Any,
                          summary: list, lang: Literal["ar", "en"], logo_data_uri: str | None) -> bytes:
    font = _font_name()
    style = ParagraphStyle("report", fontName=font, fontSize=9, leading=13,
                           alignment=2 if lang == "ar" else 0, wordWrap="CJK")
    heading = ParagraphStyle("heading", parent=style, fontSize=16, leading=22, textColor=colors.HexColor("#17364d"))

    def paragraph(value: object, heading_text: bool = False) -> Paragraph:
        text = str(value)
        if lang == "ar":
            text = get_display(arabic_reshaper.reshape(text))
        return Paragraph(html.escape(text).replace("\n", "<br/>"), heading if heading_text else style)

    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=36, rightMargin=36,
                            topMargin=36, bottomMargin=36, title=title)
    story: list = []
    if logo_data_uri and logo_data_uri.startswith("data:image/"):
        try:
            logo = Image(io.BytesIO(base64.b64decode(logo_data_uri.split(",", 1)[1])))
            logo._restrictSize(90, 36)
            story.extend([logo, Spacer(1, 8)])
        except (ValueError, IndexError, OSError):
            pass
    story.extend([paragraph(title, True), Spacer(1, 8),
                  paragraph(format_cairo_timestamp()), Spacer(1, 8)])
    if filters.line or filters.from_date or filters.to_date:
        story.append(paragraph(f"{filters.line or '-'}  |  {filters.from_date or '-'} → {filters.to_date or '-'}"))
    for item in summary:
        story.append(paragraph(f"{item.label}: {item.value}"))
    story.append(Spacer(1, 12))
    if columns:
        data = [[paragraph(c.label) for c in columns]]
        data.extend([paragraph(format_cell_for_export(row.get(c.key), c, for_pdf=True, lang=lang))
                     for c in columns] for row in rows)
        if not rows:
            data.append([paragraph("لا توجد بيانات" if lang == "ar" else "No records")] + [""] * (len(columns) - 1))
        table = Table(data, colWidths=[doc.width / len(columns)] * len(columns), repeatRows=1)
        table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dcebf0")),
                                   ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b7cbd2")),
                                   ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        story.append(table)
    doc.build(story)
    return out.getvalue()
