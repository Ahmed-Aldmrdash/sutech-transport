import pytest

from app.modules.reports.generators.pdf_fallback import generate_fallback_pdf
from app.modules.reports.schemas import ReportAppliedFilters, ReportColumnSchema, ReportSummaryItem


@pytest.mark.parametrize("lang,title,label", [("ar", "تقرير المدفوعات", "المبلغ"), ("en", "Payments report", "Amount")])
def test_pdf_fallback_renders_report(lang, title, label):
    pdf = generate_fallback_pdf(
        title=title,
        columns=[ReportColumnSchema(key="amount", label=label, kind="money")],
        rows=[{"amount": 125000}],
        filters=ReportAppliedFilters(),
        summary=[ReportSummaryItem(label=label, value="1250")],
        lang=lang,
        logo_data_uri=None,
    )
    assert pdf.startswith(b"%PDF-")
    assert pdf.rstrip().endswith(b"%%EOF")
