# Technical Specification — Subscriptions, Payments, Digital Student Card & Service Requests
**Project:** Campus Life Companion (Smart University Transportation System)  
**Author:** Ahmed Shafiq Ragab Shafiq  
**Tech Stack:** Python 3.11+ · FastAPI · SQLAlchemy 2.0 (Async) · PostgreSQL · Ed25519 Cryptography

---

## 1. Module Architecture Overview

This module manages the complete lifecycle of student transportation subscriptions, temporary seat reservations, payment receipt verification, cryptographic digital student cards, and student/guardian service requests (`route_change`, `refund`, `complaint`).

```text
┌───────────────────┐     24h Hold     ┌─────────────────────┐
│   Student App     │ ───────────────► │   subscriptions     │
└───────────────────┘                  └──────────┬──────────┘
         │                                        │
         │ Upload Receipt                         │ Verified Active
         ▼                                        ▼
┌───────────────────┐    Approve       ┌─────────────────────┐
│ payment_receipts  │ ───────────────► │  Ed25519 QR Card    │
└───────────────────┘                  │  (30s Dynamic TTL)  │
                                       └──────────┬──────────┘
                                                  │
                                       ┌──────────▼──────────┐
                                       │  Operations Scan    │
                                       │ (verify_active_sub) │
                                       └─────────────────────┘
```

---

## 2. Database Schema Design

All models are implemented using **SQLAlchemy 2.0 Async** conventions:
- **Primary Keys:** Unified `UUID` identifiers across transactional entities.
- **Monetary Values:** Stored as `BigInteger` in the smallest currency unit (piasters) to eliminate floating-point rounding discrepancies.
- **Timestamps:** Standardized to timezone-aware UTC (`DateTime(timezone=True)`).
- **Cross-Service Boundaries:** External references (`user_id`, `reviewed_by`) are indexed `UUID` columns without hard `ForeignKey` constraints across independent service modules.

### 2.1 Entity-Relationship Diagram

```text
routes (1) ──────< (N) stops
  │
  └──────────────< (N) subscriptions (N) >────── (1) stops
                            │
                            ├──────< (N) payment_receipts
                            └──────< (N) service_requests (1) ──────< (N) request_attachments
```

### 2.2 Table Definitions

#### 1) `routes`
| Column | Type | Constraints / Values | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `Primary Key` | Unique route identifier |
| `name` | `String(150)` | `Not Null, Indexed` | Route display name |
| `capacity` | `Integer` | `Not Null` | Maximum available seat capacity on the route |
| `price` | `BigInteger` | `Not Null` | Subscription fee in piasters |
| `is_active` | `Boolean` | `Default: True` | Indicates whether the route accepts new bookings |
| `created_at` | `DateTime(UTC)` | `Default: utc_now` | Record creation timestamp |

#### 2) `stops`
| Column | Type | Constraints / Values | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `Primary Key` | Unique stop identifier |
| `route_id` | `UUID` | `FK -> routes.id (CASCADE)` | Parent route reference |
| `name` | `String(150)` | `Not Null` | Pickup/drop-off stop name |
| `order_index` | `Integer` | `Default: 0` | Sequential stop order along the route |

#### 3) `subscriptions`
| Column | Type | Constraints / Values | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `Primary Key` | Unique subscription identifier |
| `user_id` | `UUID` | `Not Null, Indexed` | Subscribed student identifier |
| `route_id` | `UUID` | `FK -> routes.id` | Selected transportation route |
| `stop_id` | `UUID` | `FK -> stops.id` | Selected boarding stop |
| `status` | `String(30)` | `pending_payment \| active \| expired \| cancelled` | Current lifecycle state |
| `reserved_until` | `DateTime(UTC)` | `Nullable` | Expiration timestamp for the 24-hour seat hold |
| `start_date` | `DateTime(UTC)` | `Nullable` | Subscription activation date |
| `end_date` | `DateTime(UTC)` | `Nullable` | Subscription expiration date |
| `created_at` | `DateTime(UTC)` | `Default: utc_now` | Reservation creation timestamp |

#### 4) `bank_settings`
| Column | Type | Constraints / Values | Description |
| :--- | :--- | :--- | :--- |
| `id` | `Integer` | `Primary Key, AutoIncrement` | Configuration record identifier |
| `bank_name` | `String(120)` | `Not Null` | Official university bank name |
| `account_number` | `String(100)` | `Not Null` | Bank account number for transfers |
| `iban` | `String(100)` | `Nullable` | International Bank Account Number |
| `instapay_alias` | `String(120)` | `Nullable` | Instant payment address (InstaPay) |
| `updated_at` | `DateTime(UTC)` | `Auto Update` | Last modification timestamp |

#### 5) `payment_receipts`
| Column | Type | Constraints / Values | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `Primary Key` | Unique receipt identifier |
| `subscription_id` | `UUID` | `FK -> subscriptions.id` | Associated subscription record |
| `user_id` | `UUID` | `Not Null, Indexed` | Student who submitted the receipt |
| `reference_number` | `String(100)` | `Unique, Not Null, Indexed` | Bank/transaction reference number (enforced unique) |
| `amount` | `BigInteger` | `Not Null` | Paid amount in piasters |
| `receipt_url` | `Text` | `Not Null` | Uploaded receipt file URL |
| `payment_method` | `String(30)` | `bank_transfer \| instapay \| pos_045a` | Payment channel |
| `status` | `String(30)` | `pending_review \| approved \| rejected` | Finance verification state |
| `rejection_reason` | `Text` | `Nullable` | Explanation provided upon rejection |
| `reviewed_by` | `UUID` | `Nullable` | Finance reviewer identifier |
| `created_at` | `DateTime(UTC)` | `Default: utc_now` | Submission timestamp |
| `reviewed_at` | `DateTime(UTC)` | `Nullable` | Review completion timestamp |

#### 6) `request_counters`
| Column | Type | Constraints / Values | Description |
| :--- | :--- | :--- | :--- |
| `id` | `Integer` | `Primary Key` | Singleton counter key (`id = 1`) |
| `last_number` | `Integer` | `Default: 0, Not Null` | Monotonic sequence counter locked via `FOR UPDATE` |

#### 7) `service_requests`
| Column | Type | Constraints / Values | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `Primary Key` | Unique request identifier |
| `request_number` | `String(40)` | `Unique, Not Null` | Human-readable sequential code (`REQ-000001`) |
| `user_id` | `UUID` | `Not Null, Indexed` | Requesting student identifier |
| `subscription_id` | `UUID` | `FK -> subscriptions.id (Nullable)` | Related subscription |
| `target_route_id` | `UUID` | `FK -> routes.id (Nullable)` | Requested destination route (`route_change`) |
| `target_stop_id` | `UUID` | `FK -> stops.id (Nullable)` | Requested destination stop (`route_change`) |
| `request_type` | `String(30)` | `route_change \| refund \| complaint` | Request category |
| `status` | `String(30)` | `pending_guardian \| pending_review \| approved \| rejected \| cancelled` | Workflow status |
| `details` | `Text` | `Not Null` | Detailed description of the request |
| `guardian_decision` | `String(20)` | `approved \| rejected (Nullable)` | Guardian approval state for route changes |
| `guardian_decided_at` | `DateTime(UTC)` | `Nullable` | Timestamp of initial guardian decision (10-minute window) |
| `reviewed_by` | `UUID` | `Nullable` | Administrative/finance reviewer identifier |
| `review_notes` | `Text` | `Nullable` | Reviewer remarks |
| `created_at` | `DateTime(UTC)` | `Default: utc_now` | Request submission timestamp |

#### 8) `request_attachments`
| Column | Type | Constraints / Values | Description |
| :--- | :--- | :--- | :--- |
| `id` | `UUID` | `Primary Key` | Unique attachment identifier |
| `request_id` | `UUID` | `FK -> service_requests.id (CASCADE)` | Parent service request |
| `file_url` | `Text` | `Not Null` | Uploaded attachment URL |
| `uploaded_at` | `DateTime(UTC)` | `Default: utc_now` | Upload timestamp |

---

## 3. Business Logic & Cross-Module Integration Rules

### 3.1 Real-Time Seat Availability (`get_available_seats`)
Available capacity is calculated dynamically without relying on background cleanup jobs for expired holds:

$$	ext{Available Seats} = \max\Big(0,\; 	ext{capacity} - ig(	ext{Count}(	ext{active}) + 	ext{Count}(	ext{pending\_payment where } 	ext{reserved\_until} > 	ext{now})ig)\Big)$$

- **24-Hour Seat Hold:** Reserving a seat creates a `pending_payment` subscription with `reserved_until = utc_now() + 24 hours`.
- **Single Active/Pending Subscription Rule:** Students with an existing `active` subscription or an unexpired `pending_payment` hold are blocked from creating duplicate reservations (`SUBSCRIPTION_ALREADY_EXISTS`).

### 3.2 Receipt Verification & Subscription Activation (`review_payment_receipt`)
- Duplicate transaction references are rejected immediately (`DUPLICATE_REFERENCE_NUMBER`).
- When a finance officer approves a receipt (`approved = True`):
  1. `payment_receipts.status` transitions to `approved` with `reviewed_by` and `reviewed_at` recorded.
  2. `subscriptions.status` transitions to `active`, `start_date` is set to `utc_now()`, `end_date` is set to `utc_now() + duration_days` (default: 120 days), and `reserved_until` is cleared.

### 3.3 Service Request Routing & Guardian 10-Minute Rule (`guardian_decide_route_change`)
- **Queue Separation:**
  - `route_change` requests initialize in `pending_guardian` state and are excluded from the finance queue (`GET /api/v1/finance/requests`).
  - `refund` and `complaint` requests initialize directly in `pending_review`.
- **Guardian 10-Minute Modification Window:** A guardian may submit or reverse their decision (`approved` ↔ `rejected`) within **10 minutes** of `guardian_decided_at`. Requests after 10 minutes fail with `GUARDIAN_WINDOW_EXPIRED`.
- **Concurrency-Safe Sequence Generation:** `next_request_number` acquires a row-level database lock (`SELECT ... FOR UPDATE`) on `request_counters` to guarantee conflict-free `REQ-000001` identifiers.

### 3.4 Cryptographic Digital Card & Operations Integration (`Ed25519 QR`)
1. **Token Generation (`generate_card_token`):**
   - Encodes a compact JSON payload (`uid`, `sid`, `rid`, `iat`, `exp`) with a **30-second TTL** to prevent screenshot sharing.
   - Signs the payload using **Ed25519** asymmetric cryptography, enabling fast offline signature verification on scanner devices via `Ed25519PublicKey`.
2. **Boarding Verification Contract (`verify_active_subscription_for_qr`):**
   - Validates three mandatory conditions in the database before granting boarding access:
     - `Subscription.status == "active"`
     - `Subscription.route_id == scanned_route_id`
     - `Subscription.end_date >= utc_now()`

---

## 4. REST API Endpoints Reference

| Method | Endpoint | Access Role | Description & Expected Behavior |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/routes` | Public / Student | Lists all active routes with real-time `available_seats`. |
| `POST` | `/api/v1/subscriptions/reserve` | Student | Places a 24-hour seat hold on a route and stop (`201 Created` or `409 Conflict`). |
| `POST` | `/api/v1/payments/receipts` | Student | Submits a payment receipt and enforces unique `reference_number`. |
| `POST` | `/api/v1/finance/receipts/{receipt_id}/review` | Finance Officer | Approves or rejects a receipt and activates the subscription on approval. |
| `POST` | `/api/v1/requests` | Student | Creates a service request (`route_change`, `refund`, `complaint`) with `REQ-xxxxxx`. |
| `POST` | `/api/v1/requests/{request_id}/guardian-decision` | Guardian | Records or updates a guardian's decision within the 10-minute window. |
| `GET` | `/api/v1/finance/requests` | Finance Officer | Retrieves `refund` and `complaint` requests while filtering out `route_change`. |

---

## 5. Key Architectural Highlights

1. **Non-Blocking Async Execution:** Built end-to-end on `AsyncSession` and FastAPI async routes for high concurrency under peak registration load.
2. **Race-Condition Protection:** Uses row-level locking (`with_for_update()`) on sequential request numbering and atomic seat capacity checks.
3. **Compact Asymmetric Signatures (`Ed25519`):** Produces short 64-byte signatures ideal for high-density QR codes and rapid mobile verification.
4. **Decoupled Service Integration:** Isolates external user/admin foreign keys as indexed UUIDs to prevent cross-module migration conflicts during repository integration.
