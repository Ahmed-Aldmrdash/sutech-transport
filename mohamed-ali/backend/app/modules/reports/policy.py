"""Owner decisions the reports need and no source we hold makes.

Nothing here has a default. Each value is unset until the owner states it (policy.configure(...) at startup,
or the REPORTS_POLICY_JSON environment variable). A report that needs an unset value answers 503
POLICY_REQUIRED naming the value; it never produces a number from a guess. Reports that do not need the value
keep working (roster and payments need none of these).

Values and the reading each one means:
  rode_states            which rider states count as "rode": any subset of waiting/boarded/checked_out/not_going/absent
                         (needs a team answer; no document defines the report's rode count)
  suspended_handling     only "count_in_subscribers_only": a suspended student stays in the subscriber count and in no
                         numerator. The draft has no suspension period, so a past suspension cannot be reconstructed.
  seat_capacity          "current_assignments_only": capacity = today's active line_assignments; ranges that start before
                                                     today are refused (CAPACITY_HISTORY_UNAVAILABLE)
                         "current_assignments_for_history": the owner accepts today's capacity for past ranges
  finance_staff_roles    roles excluded from finance subscriber counts; () means exclude nobody (explicit)
  finance_not_paid_basis "reserved_without_approved_payment" (status reserved/review_payment, no approved payment) or
                         "active_without_approved_payment" (active subscription, no approved payment)
  finance_refund_timestamp "requested_at" (requests.created_at) or "handled_at" (requests.handled_at), Cairo date
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, fields
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi import HTTPException

RIDER_STATES = ("waiting", "boarded", "checked_out", "not_going", "absent")
_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")
_CHOICES = {
    "suspended_handling": ("count_in_subscribers_only",),
    "seat_capacity": ("current_assignments_only", "current_assignments_for_history"),
    "finance_not_paid_basis": ("reserved_without_approved_payment", "active_without_approved_payment"),
    "finance_refund_timestamp": ("requested_at", "handled_at"),
}


@dataclass(frozen=True)
class ReportsPolicy:
    rode_states: tuple[str, ...] | None = None
    suspended_handling: str | None = None
    seat_capacity: str | None = None
    finance_staff_roles: tuple[str, ...] | None = None
    finance_not_paid_basis: str | None = None
    finance_refund_timestamp: str | None = None


_current: ReportsPolicy | None = None


def _validate(p: ReportsPolicy) -> ReportsPolicy:
    if p.rode_states is not None:
        if not p.rode_states or any(s not in RIDER_STATES for s in p.rode_states):
            raise ValueError(f"rode_states must be a non-empty subset of {RIDER_STATES}")
    for name, allowed in _CHOICES.items():
        v = getattr(p, name)
        if v is not None and v not in allowed:
            raise ValueError(f"{name} must be one of {allowed}")
    if p.finance_staff_roles is not None and any(not _IDENT.match(r) for r in p.finance_staff_roles):
        raise ValueError("finance_staff_roles holds role names (lowercase letters, digits, underscore)")
    return p


def configure(policy: ReportsPolicy | None) -> None:
    global _current
    _current = _validate(policy) if policy is not None else None


def from_dict(data: dict) -> ReportsPolicy:
    known = {f.name for f in fields(ReportsPolicy)}
    extra = set(data) - known
    if extra:
        raise ValueError(f"unknown policy keys: {sorted(extra)}")
    d = dict(data)
    for k in ("rode_states", "finance_staff_roles"):
        if d.get(k) is not None:
            d[k] = tuple(d[k])
    return _validate(ReportsPolicy(**d))


def get() -> ReportsPolicy:
    global _current
    if _current is None:
        raw = os.environ.get("REPORTS_POLICY_JSON")
        _current = from_dict(json.loads(raw)) if raw else ReportsPolicy()
    return _current


def required(name: str, report: str) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={
            "code": "POLICY_REQUIRED",
            "message": f"The {report} report needs the owner's decision on '{name}' before it can return numbers.",
            "policy": name,
            "report": report,
        },
    )


def rode_sql(report: str) -> str:
    states = get().rode_states
    if states is None:
        raise required("rode_states", report)
    return ", ".join(f"'{s}'" for s in states)


def require_suspended(report: str) -> None:
    if get().suspended_handling is None:
        raise required("suspended_handling", report)


def require_capacity(report: str, from_date: date) -> None:
    mode = get().seat_capacity
    if mode is None:
        raise required("seat_capacity", report)
    today = datetime.now(ZoneInfo("Africa/Cairo")).date()
    if mode == "current_assignments_only" and from_date < today:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "CAPACITY_HISTORY_UNAVAILABLE",
                "message": "Seat capacity for past days cannot be reconstructed: only today's bus assignments are stored.",
            },
        )


def finance() -> ReportsPolicy:
    p = get()
    for name in ("finance_staff_roles", "finance_not_paid_basis", "finance_refund_timestamp"):
        if getattr(p, name) is None:
            raise required(name, "finance_summary")
    return p
