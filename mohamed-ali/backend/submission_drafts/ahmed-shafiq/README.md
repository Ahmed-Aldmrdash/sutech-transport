# Ahmed Shafiq submissions

The files in this folder are preserved as review material and are not imported by the shared application.

- `ahmed_shafiq_operations.py` and `ahmed_subscriptions_payments.py` are the earlier submissions.
- `operations_async_candidate.py` and `subscriptions_payments_async_candidate.py` are the async candidates from branch `Ahmed-Shafiq--backend`.

The async candidates are not ready to activate unchanged. They define a separate auth shim, assume `routes` / `route_id` / `user_id`, and use status values that do not match the current frontend contract (`lines` / `line_id` / shared account id; `reserved` / `payment_review`). Review and port their models, routes, and services into the assigned modules before registering them. Do not import the candidate files from `app`.
