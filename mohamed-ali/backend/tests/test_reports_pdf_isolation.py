"""weasyprint is imported only when a PDF is requested.

Each case runs in a fresh Python process so import state is clean.
No database, network or AI. Does not check how a PDF looks.
"""
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

BACKEND = str(Path(__file__).resolve().parents[1])

BLOCK = "import sys; sys.modules['weasyprint'] = None\n"

COMMON = textwrap.dedent(
    """
    from app.modules.reports.generators import generate_excel_report, generate_pdf_report
    from app.modules.reports.schemas import ReportAppliedFilters, ReportColumnSchema, ReportSummaryItem
    """
)


def run(code):
    return subprocess.run(
        [sys.executable, "-c", code], cwd=BACKEND, capture_output=True, text=True, timeout=120
    )


class PdfIsolationTests(unittest.TestCase):
    def test_router_imports_without_weasyprint(self):
        r = run(BLOCK + "import app.modules.reports.router; print('IMPORT_OK')")
        self.assertIn("IMPORT_OK", r.stdout, r.stderr[-800:])

    def test_pdf_call_fails_loudly_without_weasyprint(self):
        code = BLOCK + COMMON + textwrap.dedent(
            """
            try:
                generate_pdf_report(title="t", columns=[], rows=[], filters=ReportAppliedFilters(), summary=[])
                print('NO_ERROR')
            except ImportError:
                print('IMPORT_ERROR')
            """
        )
        r = run(code)
        self.assertIn("IMPORT_ERROR", r.stdout, r.stdout + r.stderr[-800:])
        self.assertNotIn("NO_ERROR", r.stdout)

    def test_pdf_too_many_rows_still_rejected_first(self):
        code = BLOCK + COMMON + textwrap.dedent(
            """
            try:
                generate_pdf_report(title="t", columns=[], rows=[{}] * 2001, filters=ReportAppliedFilters(), summary=[])
            except ValueError as e:
                print('VALUE_ERROR', 'REPORT_TOO_LARGE_FOR_PDF' in str(e))
            """
        )
        r = run(code)
        self.assertIn("VALUE_ERROR True", r.stdout, r.stdout + r.stderr[-800:])

    def test_excel_works_without_weasyprint(self):
        code = BLOCK + COMMON + textwrap.dedent(
            """
            b = generate_excel_report(title="t", columns=[], rows=[], filters=ReportAppliedFilters(), summary=[], lang="ar")
            print('XLSX', b[:2])
            """
        )
        r = run(code)
        self.assertIn("XLSX b'PK'", r.stdout, r.stdout + r.stderr[-800:])

    def test_real_pdf_bytes_required(self):
        code = COMMON + textwrap.dedent(
            """
            import weasyprint
            b = generate_pdf_report(title="t", columns=[], rows=[], filters=ReportAppliedFilters(), summary=[], lang="ar")
            print('PDF', b[:5])
            """
        )
        r = run(code)
        self.assertIn("PDF b'%PDF-'", r.stdout, r.stdout + r.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
