# INTEGRATION_REQUIRED (for Ali), Abdullah's part: assistant, reports, stats. 29 Nov 2026

Nothing here is deployed, registered, committed or merged. Test results below are from a sandbox (Python 3.12,
throwaway Postgres built from Shafiq's draft DDL). Not run: Windows/Python 3.14, the team's real database, the real AI engine.

## A. Working (code written and tested against the draft table names)
- Reports roster and payments (JSON/Excel/PDF paths as in the 65 tree), on Shafiq's Postgres draft names. No policy needed.
- Audit view/search: unchanged from the 65 tree.
- Watchlist rider status: `DraftRiderStatusProvider` (stats/draft_rider_status.py). Morning trip = outbound.
  Data faults raise named 409s: RIDER_ROW_MISSING, RIDER_ROW_AMBIGUOUS, RIDER_STATE_UNMAPPED.
- Assistant: sends question + history + `student_context` (assistant/student_context.py) from subscriptions,
  payments, requests, trips, buses, lines, stops, terms. Only the HANDOFF keys, max 2500 chars, no phone/email/ID.
  next_trip is sent without `eta_minutes` (no ETA source) and without `campus_arrival` (the line has a window, not one time).
  A missing draft table/column (SQLSTATE 42P01/42703) returns no context and logs it; any other DB error propagates.
- Overview lines part (stats/draft_overview.py): per active line, from the morning (outbound) trip: status, riders,
  bus, driver, replaced, delay. Assumptions: trips.bus_id is the current bus after a replacement; the latest delay report is
  the current delay; a service day is a day with a trip. `rode` uses the same policy field as the reports.

## B. Returns 503 POLICY_REQUIRED until an owner sets the value (our code is finished, the decision is missing)
Set through `REPORTS_POLICY_JSON` or `reports.policy.configure()`. Each report asks only for its own fields.
- Attendance: `suspended_handling`, `rode_states`.
- Seat occupancy: `seat_capacity`, `rode_states`. `current_assignments_only` for a range starting before today
  returns 422 CAPACITY_HISTORY_UNAVAILABLE; no past capacity is invented.
- Finance summary: `finance_staff_roles`, `finance_not_paid_basis`, `finance_refund_timestamp`. A refund in the period
  with no subscription_id returns 409 REFUND_UNATTRIBUTED; the code does not drop it or invent a line row.
- Overview lines: `rode_states`.
Attendance and occupancy period coverage: the drafts only keep activated_at/cancelled_at plus the current status, so a
past suspension cannot be reconstructed.

## C. Returns an error today, our code is finished but its source is not ours
- `GET /admin/sg/overview` and `GET /admin/overview` return 503 OVERVIEW_SOURCE_MISSING (`source` = sos, events, violations
  or office_queues) because the response needs emergencies, events, violations_new and queues, and those tables
  are not in the drafts. DraftOverviewProvider takes each as a callable from its owner; once passed, the endpoint returns the
  full body (tested with stand-in callables). `gps_offline` also needs a threshold nobody defined.
- Lines with two buses: the contract carries one `bus` per line. Two outbound trips on a line in one day return 409
  OVERVIEW_TRIP_AMBIGUOUS; a no-trip line with two assignments returns 409 OVERVIEW_LINE_BUS_AMBIGUOUS. Needs a contract answer
  (lines 1 and 14). Also named: OVERVIEW_LINE_BUS_MISSING, OVERVIEW_DRIVER_MISSING.

## C2. Not touched
- Events endpoints: the Backend-Tasks PDF (page 6) lists them as a proposal, not a distributed assignment.

## D. Team missing (needs Ali / owners; not code we can finish)
1. Router registration for reports, assistant, stats; the migrations for `assistant_rate_events` (proposal/assistant_rate_events.sql
   is a proposal only) and `sg_watchlist`. Without the first table `/assistant/ask` fails at the rate limiter.
2. Final shared models: this code reads Shafiq's draft names and may need renames at merge. Identity (`auth_accounts`
   as the student key) is a baseline of the 65 tree, unconfirmed by any source; change it in reports/schema_map.py.
3. Audit table DDL and the export action/area enum.
4. The policy values in B, the capacity function per line (PDF: Shafiq/Nabil), the line-with-two-buses contract answer.
5. Subscription status spelling: draft enum `review_payment`, AI HANDOFF `payment_review` (student_context sends the HANDOFF value).
   Draft rider_state has no `suspended`.

## E. Tests
122 run, OK, with Postgres (candidate tree). 122 run, 15 skipped, OK without pgserver (his case). On a copy outside a checkout, 2 more skip when
`frontend/openapi.json` is not in the checkout.

## Measured Windows result and delivery limits
Windows / Python 3.14.0: 122 tests, OK, 15 skipped, exit code 0; 107 passed. The team database and real AI engine were not tested.
This is a code handoff with unresolved integration requirements, not a fully working deployed service. Attendance, occupancy and finance require explicit policy configuration. Both overviews require additional data-source hooks. Router registration, shared-table reconciliation, audit export values and migration requirements remain as described above.
Use branch abdullah-main-integration for this delivery. Keep abdullah-work; no branch deletion is requested.
