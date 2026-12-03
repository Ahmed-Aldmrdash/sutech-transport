"""Export safety and language. Fake rows only. No database, network or AI.

Excel: text that starts with = + - @ must stay literal text (never a formula); real numbers,
including negative ones, stay numbers. PDF: the English file has no fixed Arabic text and shows EGP.
The rendered look was checked by eye on an actual Arabic and English PDF; this test checks the HTML."""
import io
import sys
import types
import unittest
from datetime import date

import openpyxl

from app.modules.reports.generators import generate_excel_report, generate_pdf_report
from app.modules.reports.schemas import ReportAppliedFilters, ReportColumnSchema, ReportSummaryItem

COLS = [
    ReportColumnSchema(key="name", label="Name", kind="text"),
    ReportColumnSchema(key="amount", label="Amount", kind="money"),
    ReportColumnSchema(key="n", label="N", kind="number"),
]
FILTERS = ReportAppliedFilters(line=None, from_date=date(2026, 11, 1), to_date=date(2026, 11, 29))
ATTACKS = ["=1+1", "+1+1", "-1+1", "@SUM(A1)", '=HYPERLINK("http://x.invalid","a")']


def xlsx(rows):
    data = generate_excel_report(title="t", columns=COLS, rows=rows, filters=FILTERS, summary=[], lang="en")
    return openpyxl.load_workbook(io.BytesIO(data)).active


class ExcelLiteralText(unittest.TestCase):
    def test_text_starting_with_formula_chars_stays_text(self):
        ws = xlsx([{"name": a, "amount": 100, "n": 1} for a in ATTACKS])
        for i, attack in enumerate(ATTACKS):
            cell = ws.cell(row=5 + i, column=1)
            self.assertEqual(cell.value, attack)
            self.assertNotEqual(cell.data_type, "f")

    def test_numbers_including_negative_stay_numbers(self):
        ws = xlsx([{"name": "x", "amount": -2500, "n": -3}])
        self.assertEqual(ws.cell(row=5, column=2).value, -25.0)
        self.assertEqual(ws.cell(row=5, column=3).value, -3)
        self.assertEqual(ws.cell(row=5, column=2).data_type, "n")
        self.assertEqual(ws.cell(row=5, column=3).data_type, "n")


class PdfLanguage(unittest.TestCase):
    def render_html(self, lang):
        captured = {}

        class FakeHTML:
            def __init__(self, string):
                captured["html"] = string

            def write_pdf(self):
                return b"%PDF-fake"

        saved = sys.modules.get("weasyprint")
        sys.modules["weasyprint"] = types.SimpleNamespace(HTML=FakeHTML)
        try:
            generate_pdf_report(title="T", columns=COLS, rows=[{"name": "A", "amount": 150000, "n": 1}],
                                filters=FILTERS, summary=[ReportSummaryItem(label="L", value="1")], lang=lang)
        finally:
            if saved is None:
                del sys.modules["weasyprint"]
            else:
                sys.modules["weasyprint"] = saved
        return captured["html"]

    def test_english_pdf_has_no_arabic_letters_and_uses_egp(self):
        html = self.render_html("en")
        self.assertFalse([c for c in html if "\u0600" <= c <= "\u06ff"])
        self.assertIn("1,500.00 EGP", html)
        self.assertIn("Generated (Cairo):", html)

    def test_arabic_pdf_keeps_arabic_labels_and_pound_sign(self):
        html = self.render_html("ar")
        self.assertIn("الفترة:", html)
        self.assertIn("1,500.00 ج.م", html)


if __name__ == "__main__":
    unittest.main()
