"""Mapping between the reports SQL and the shared operations / subscriptions models.

BASE MODEL, documented rather than assumed. The distribution document (Backend-Tasks,
page 1, "ملاحظة على جزء التشغيل") records two operations drafts - Nabil's on MySQL and
Shafiq's on Postgres with 29 endpoints ready - and says that, to save time, Nabil
continues the operations part built on the Postgres draft because it sits on the same
base database, adding his rules on top. The tables below are that Postgres draft's:
lines, stops, drivers, buses, line_assignments, trips, trip_riders, trip_delays,
trip_replacements, absences, bus_live_positions, terms, subscriptions, payments,
payment_settings, requests. Nabil's MySQL Schema.sql is a prototype of the same
entities, not the target.

THE IDENTITY VALUE IS NOT SETTLED BY ANY SOURCE WE HOLD (it is the baseline the 65-test tree already uses). They live here, in one place, as
explicit assumptions, so that a confirmation changes one line and nothing else.

A) IDENTITY. The student key is the shared account table, with the university number in
   its identifier column. What supports it: the drafts type student_id as UUID with the
   comment "users (no FK)" and "confirm columns at merge", and the contract returns
   student_id and identifier as two separate strings. What does not: no document says the
   key is auth_accounts. If the team says it is a separate students table, change
   STUDENT_TABLE / STUDENT_KEY / STUDENT_IDENTIFIER / STUDENT_NAME.

B) RODE is NOT here any more: it is an owner decision with no default, see policy.py (rode_states).
"""

STUDENT_TABLE = "auth_accounts"
STUDENT_KEY = "id"
STUDENT_IDENTIFIER = "identifier"
STUDENT_NAME = "name"
STUDENT_ROLE = "role"



def subscription_on_day_sql(sub_alias: str, day_expr: str) -> str:
    """SQL predicate: the subscription was live on the given service day.

    Uses the draft's own fields: the subscription has activated_at / cancelled_at, the
    term has starts_on / ends_on. `status` is the CURRENT state and is deliberately not
    used to judge a past day - an expired or cancelled subscription was still live on the
    days before it ended. This is the historical cutoff the agreement implies: a student
    has no "rode" record before the subscription started (line 479), and the attendance
    report is one row per line per service day (line 538).
    """
    return f"""
              {sub_alias}.activated_at IS NOT NULL
              AND {sub_alias}.activated_at < ({day_expr} + INTERVAL '1 day')
              AND ({sub_alias}.cancelled_at IS NULL OR {sub_alias}.cancelled_at >= {day_expr}::timestamptz)
              AND {day_expr} BETWEEN
                  (SELECT tm.starts_on FROM terms tm WHERE tm.id = {sub_alias}.term_id)
              AND (SELECT tm.ends_on FROM terms tm WHERE tm.id = {sub_alias}.term_id)
    """
