import json, os, unittest
from fastapi import HTTPException
from app.modules.reports import policy as rp


class ReportsPolicyTests(unittest.TestCase):
    def tearDown(self) -> None:
        rp.configure(None)
        os.environ.pop("REPORTS_POLICY_JSON", None)

    def test_nothing_is_decided_by_default(self) -> None:
        rp.configure(None)
        self.assertEqual(rp.get(), rp.ReportsPolicy())
        for call, name in ((lambda: rp.rode_sql("attendance"), "rode_states"),
                           (lambda: rp.require_suspended("attendance"), "suspended_handling"),
                           (lambda: rp.finance(), "finance_staff_roles")):
            with self.assertRaises(HTTPException) as cm:
                call()
            self.assertEqual(cm.exception.status_code, 503)
            self.assertEqual(cm.exception.detail["code"], "POLICY_REQUIRED")
            self.assertEqual(cm.exception.detail["policy"], name)

    def test_values_are_validated_before_they_reach_sql(self) -> None:
        with self.assertRaises(ValueError):
            rp.configure(rp.ReportsPolicy(rode_states=("boarded'; DROP TABLE x;--",)))
        with self.assertRaises(ValueError):
            rp.configure(rp.ReportsPolicy(finance_staff_roles=("Employee; --",)))
        with self.assertRaises(ValueError):
            rp.configure(rp.ReportsPolicy(finance_refund_timestamp="whenever"))
        with self.assertRaises(ValueError):
            rp.from_dict({"unknown_key": 1})

    def test_environment_json_and_empty_staff_roles_is_explicit(self) -> None:
        os.environ["REPORTS_POLICY_JSON"] = json.dumps({
            "rode_states": ["boarded"], "finance_staff_roles": [],
            "finance_not_paid_basis": "reserved_without_approved_payment", "finance_refund_timestamp": "requested_at"})
        rp.configure(None)
        self.assertEqual(rp.rode_sql("attendance"), "'boarded'")
        self.assertEqual(rp.finance().finance_staff_roles, ())  # () = exclude nobody, a stated choice


if __name__ == "__main__":
    unittest.main()
