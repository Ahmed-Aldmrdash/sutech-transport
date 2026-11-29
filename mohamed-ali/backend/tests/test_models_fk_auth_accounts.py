"""Regression check (no database): the 3 model FKs and the audit join must target auth_accounts, not the missing `users` table."""
import re
import unittest
from pathlib import Path

M = Path(__file__).resolve().parents[1] / "app" / "modules"


class AccountFkTest(unittest.TestCase):
    def test_no_foreign_key_to_missing_users_table(self):
        for rel in ("reports/models.py", "assistant/models.py"):
            self.assertNotIn('ForeignKey("users.id"', (M / rel).read_text(encoding="utf-8"), rel)

    def test_foreign_keys_target_auth_accounts(self):
        self.assertEqual((M / "reports/models.py").read_text(encoding="utf-8").count('ForeignKey("auth_accounts.id"'), 2)
        self.assertEqual((M / "assistant/models.py").read_text(encoding="utf-8").count('ForeignKey("auth_accounts.id"'), 1)

    def test_audit_join_uses_auth_accounts(self):
        sql = (M / "reports/repository.py").read_text(encoding="utf-8")
        self.assertIn("LEFT JOIN auth_accounts u ON u.id = al.actor_id", sql)
        self.assertNotIn("LEFT JOIN users u ON u.id = al.actor_id", sql)


if __name__ == "__main__":
    unittest.main()
