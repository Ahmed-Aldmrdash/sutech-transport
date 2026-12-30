# PostgreSQL functional tests

Install the optional local PostgreSQL runtime in the backend virtual environment.

```powershell
python -m pip install -r requirements-dev.txt
python -m pip install -r requirements-postgres-test.txt
python -m pytest -q tests/test_reports_finance_summary_pg.py tests/test_assistant_student_context_pg.py tests/test_stats_draft_overview_pg.py tests/test_stats_draft_rider_status_pg.py tests/test_reports_draft_schema_pg.py
```

These tests start a temporary PostgreSQL instance and remove its data directory after each test. The fixture also supports the existing `pgserver` package when installed. The optional runtime is not required to run the application.
