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
3. One row per rent slot (see Backend): unit, tenant, rent, already paid, still owed,
   status (Paid / Part paid / Not paid / Not billed yet / Online payment being confirmed).
   Pending-online rows cannot be ticked. Fully paid rows can be ticked for advance only.
   Each ticked row has "Paid for: this month / +1 / +2 / +3 months / custom amount" and shows
   the months it covers.
4. Tick who paid. A ticked row fills **amount = still owed**, **date = today**, **method = the
   one chosen at the top** (default cash). Each can be changed per row; reference optional.
   "Tick all unpaid" shortcut.
5. **Review** (server check, writes nothing) → per-row allocations, the new invoices to be
   created (tenant, unit, month), "This sends N receipts" → **Record**. If anything changed
   since review, the manager is asked to review again.

Rows are keyed by rent slot, not tenant. A tenant renting two units shows twice, and a unit
that changed tenant mid-month shows both leases. A lease and its renewal never show twice for
one invoice.

## Backend (revised 6 Dec after Codex review)

### Rows: one per billing slot, not per lease
A row is one **rent slot** for (unit, month), resolved with the same rules as
`generate_rent_invoices` so the checklist never bills what automatic billing would not:
- An existing non-void, non-opening-balance rent invoice for the month owns the slot (keyed by
  invoice id). A renewal whose parent already holds that month's invoice does **not** get a
  second row: the parent's invoice is the single row, labelled with the current lease.
- No invoice yet: one row per lease that `generate_rent_invoices` would bill (active/ended
  inside lease dates, `billed_from` respected, renewal skipped when the parent billed it).
- Same unit, tenant change mid-month: today's billing gives each lease a full month's rent (no
  proration). The checklist shows both rows and follows that rule. It does not prorate
  differently. Proration stays a separate owner question.
- Server refuses a request where two rows resolve to the same invoice/slot.

### Request
`POST .../month/preview/` and `POST .../month/`:
`property, month, send_receipts, operation_id (record only), review (record only),
rows: [{slot, amount, paid_on, method, reference}]`.
- `amount` is the only money input. "+1/+2/+3 months" is a frontend shortcut that fills
  `amount = owed_this_month + n × rent`.
- **Allocation (deterministic):** first this month's slot balance, then the **same tenancy's**
  (lease + renewal chain) later months in order: existing open invoices first, then new rent
  invoices after the last billed month, using `advance_invoices` rules. Active lease only,
  never past the lease end, at most 12 extra months per row. The leftover is a part payment on
  the last month. No earlier arrears are touched (Record payment covers those). Too much
  money is refused with the amount that fits.
- A fully paid month is still selectable as **advance only** (amount goes straight to later
  months). Rows with an online payment pending cannot be selected.
- `send_receipts` is accepted as true **only when `month` is the current month**, otherwise 400.

### Preview response
Per row: allocations `[{month, invoice ref | "new", applied, balance_after}]`, months
covered, `new_invoices` (tenant, unit, month), `receipts_to_send` (count of receipts that will
notify), totals, and `review`: a hash of the exact allocations, new invoices and receipt
count.

### Record = recheck under locks, then write
1. Fingerprint over property, month, send_receipts and rows. A replay with the same
   `operation_id` and fingerprint returns the earlier receipts. The replay rechecks current
   scope for **every** receipt's invoice property and lease (renewal parents included):
   anything out of scope gives 403 and nothing is shown.
2. Locks: collect every lease that owns a target invoice, each row's lease, and their
   renewal parents. Lock in **global pk order**, then the invoices in pk order. Same order as
   `record_tenant_payment`/`history`.
3. Recompute the plan under the locks. If its `review` hash differs from the one sent, return
   409 "Something changed since you reviewed, review again". Nothing is written and what the
   manager accepted is never silently changed.
4. Write invoices and payments. All or nothing.

### Notices
- Context var carries what to suppress. Rent invoices created by the checklist **never**
  send `invoice.issued`. A receipt (`payment.confirmed`) is sent only when `send_receipts` is
  true **and** the allocation's month is the current month or later. Allocations for past
  months stay quiet even in a mixed request.
- One receipt per invoice (existing model), so a row covering this month + 2 ahead with
  receipts on means **3 receipts**. Preview counts exactly that. Whether to combine receipts
  stays open (owner).
- Fiscal handling unchanged: `fiscal = month >= current month`, as `history`. The audit
  `Payment.recorded_by`/operation fields are kept.
- Notices are outbox rows only (no SMTP, PDF or network inside the transaction). Verify that
  the PDF attachment is produced by the worker, not at enqueue.

### Bounds and efficiency
- Sheet: max 300 slots. Save: max 100 ticked rows **and** max 400 allocations in total.
  Above that, refuse and ask the manager to save in parts.
- GET and preview: fixed query count regardless of rows (batched leases, invoices, renewal
  parents, pending collections). Tests at 1 and 50 rows must match.
- Record: writes grow with allocations (one invoice + one payment each). Measure
  queries per allocation and assert a constant per-allocation bound.

### Tests
Shared slot (renewal + parent both selected → refused), advance across renewal and lease
end, mid-month tenant change (two rows, no double invoice beyond existing billing), stale
review → 409, replay with lost scope → 403, notices (off, on, mixed past/current/advance),
bounds, query counts, and scope: a manager can't see or record other properties.
**Real PostgreSQL** concurrent probes (as for 5 Dec): overlapping checklist batches;
checklist vs history, single payment, advance, renewal and archive. No deadlock and no
overpayment.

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
