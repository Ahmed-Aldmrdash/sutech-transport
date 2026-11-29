"""Regression check (no database needed): the reports SQL must not use a bare
`:param IS NULL`, which asyncpg cannot type. Fails on the pre-fix file, passes after."""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1] / "app" / "modules" / "reports" / "repository.py"


class NullableFilterCastTest(unittest.TestCase):
    def test_no_untyped_null_check_on_optional_filters(self):
        sql = REPO.read_text(encoding="utf-8")
        bare = re.findall(r"\(:(?:line|area) IS NULL", sql)
        self.assertEqual(bare, [], "asyncpg needs CAST(:x AS text) IS NULL for optional filters")

    def test_optional_filters_are_cast(self):
        sql = REPO.read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"CAST\(:line AS text\) IS NULL", sql)), 5)
        self.assertEqual(len(re.findall(r"CAST\(:area AS text\) IS NULL", sql)), 1)


if __name__ == "__main__":
    unittest.main()
