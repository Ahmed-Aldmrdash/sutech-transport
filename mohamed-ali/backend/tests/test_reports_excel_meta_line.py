"""The merged filter line in row 2 of the Excel report wraps and has enough height.
Fake rows only. Does not open Excel; checks cell properties."""
import io
import math
import unittest
from datetime import date

import openpyxl
from openpyxl.utils import get_column_letter

from app.modules.reports.generators import generate_excel_report
from app.modules.reports.schemas import ReportAppliedFilters, ReportColumnSchema


def build(ncols, lang="ar"):
    cols = [ReportColumnSchema(key=f"c{i}", label=f"عمود {i}", kind="text") for i in range(ncols)]
    rows = [{f"c{i}": "x" for i in range(ncols)}]
    flt = ReportAppliedFilters(line="الكل", from_date=date(2026, 11, 1), to_date=date(2026, 11, 29))
    data = generate_excel_report(title="t", columns=cols, rows=rows, filters=flt, summary=[], lang=lang)
    return openpyxl.load_workbook(io.BytesIO(data)).active


class MetaLineTests(unittest.TestCase):
    def check(self, ncols, lang):
        ws = build(ncols, lang)
        cell = ws["A2"]
        self.assertTrue(cell.alignment.wrap_text)
        width = sum(ws.column_dimensions[get_column_letter(i)].width for i in range(1, ncols + 1))
        lines = math.ceil(len(cell.value) / int(width))
        self.assertGreaterEqual(ws.row_dimensions[2].height, 14 * lines + 8 if lines > 1 else 22)

    def test_one_column(self):
        self.check(1, "ar")

    def test_three_columns(self):
        self.check(3, "ar")

    def test_eight_columns_english(self):
        self.check(8, "en")


if __name__ == "__main__":
    unittest.main()
