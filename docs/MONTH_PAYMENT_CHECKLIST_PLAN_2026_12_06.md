# Month payment checklist — plan (6 Dec 2026)

Status: PLAN ONLY. Nothing built. Branch `feature/month-payment-checklist` from `main` 42d274f.

## Why

Today a manager records rent one tenant at a time (Receipts > Record payment, or Record several
months). At month end the real job is "who in this property paid this month?". The checklist
answers that on one screen and records everyone who paid in one save.

A multi-tenant spreadsheet upload stays parked until a beta manager needs to bring in a lot of
history. Per-tenant upload already exists for that.

## What the manager sees

1. Receipts > **Record a month** (wide drawer, same `FormModal` as Record several months).
2. Pick **property** (only those they manage) and **month** (default: this month; any past month;
   up to next month, same limit as today).
3. One row per lease that covers that month: unit, tenant, rent, already paid, still owed,
   status (Paid / Part paid / Not paid / Not billed yet / Online payment being confirmed).
   Fully paid and pending-online rows show but cannot be ticked.
4. Tick who paid. A ticked row fills **amount = still owed**, **date = today**, **method = the
   one chosen at the top** (default cash). Each can be changed per row; reference optional.
   "Tick all unpaid" shortcut.
5. **Review** (server check, writes nothing) → per-row result or plain error → **Record N
   payments**. One receipt per invoice, as today.

Rows are keyed by **lease**, not tenant, so a tenant renting two units shows twice and a unit
that changed tenant mid-month shows both leases. This avoids the "more than one lease covers
this month" refusal the per-tenant tool has.

## Backend

- `GET /billing/payments/month/?property=<id>&month=YYYY-MM` — the sheet. Leases active/ended
  overlapping the month in that property (property-scoped as every billing view), their rent
  invoice for that month (incl. renewal parent), balance, pending-online flag. Fixed query
  count regardless of size (target: ≤6 queries, measured in a test as in
  `test_batch_efficiency.py`). Cap 300 rows; above that, refuse with a message (largest plan
  tier is 251+ units; revisit if a real property exceeds it).
- `POST /billing/payments/month/preview/` and `POST /billing/payments/month/` — body:
  `property, month, operation_id, rows: [{lease, amount, paid_on, method, reference}]`.
  - Reuse `history.py`: invoice creation for a missing month (`create_invoice`, fiscal only when
    month ≥ current month), `record_payment`, the "already paid / pending online / more than
    owed / before billing started" checks. Factor the per-row check out of `plan_history` so
    both tools share it rather than copying it.
  - Locks: all ticked leases `select_for_update` in id order, then their invoices in id order
    — same order as every other money path (no new deadlock shape).
  - One `operation_id` for the whole sheet, fingerprint over all rows; a repeat returns the
    same receipts (200), different details refused — same contract as `history`.
  - Replay outside current property scope → 403, as `record`/`history` do.
  - Amount > owed refused (advance stays on Record payment). Part payments allowed.

## Owner decisions (6 Dec)

1. All or nothing: **yes**.
2. Receipts: **never for past months**; switch **on** for the current month, and Review states
   "This sends N receipts" so email volume is visible before saving.
3. Lives on Receipts next to Record payment.
4. Method default cash, one picker for all rows.
5. **Only months inside the lease** are offered (lease start .. effective end), for past records.
6. **Advance per row:** "Paid for: this month / +1 / +2 / +3 months" or a **custom amount**;
   Dwella shows how many months it covers (leftover = part payment on the last month). Never
   past lease end, max 12 (`advance_invoices` rules). Active leases only.
7. **Missing invoices** (past, current, advance) are created only after the manager accepts;
   Review lists which tenants/months get a new invoice. Created quietly unless the receipt
   switch is on for the current month.

Found while planning: Record several months queued invoice + receipt notices for every month
(live since 5 Dec). Fixed in 321bc87 (`quiet_billing_notices`), not yet deployed.

## Steps (small commits)

1. Backend: shared row check refactor in `history.py` (no behaviour change; existing
   `test_history.py` must stay green).
2. Backend: month sheet GET + query-count test + scope tests.
3. Backend: preview/record + all-or-nothing, replay, scope, lock-order, part-payment tests.
4. Figma frame for the drawer (desktop + 390px) for review before frontend.
5. Frontend drawer + Node tests for row state/validation.
6. Browser pass on scratch data (desktop + narrow), then PR. No push/deploy without the owner.
