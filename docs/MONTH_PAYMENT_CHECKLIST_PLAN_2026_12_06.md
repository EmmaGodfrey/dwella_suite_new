# Month payment checklist — plan (6 Dec 2026)

Status (8 December 2026): implemented and validated locally on `feature/month-payment-checklist`,
based on production notice fix cf60f11. Review focus and mobile pending-row layout are fixed.
The second tool is now implemented too; see [Rent payment spreadsheets](RENT_PAYMENT_SPREADSHEETS.md).
Neither tool has been deployed. The sections below preserve the agreed implementation plan.

## Why

Today a manager records rent one tenant at a time (Receipts > Record payment, or Record several
months). At month end the real job is "who in this property paid this month?". The checklist
answers that on one screen and records everyone who paid in one save.

A multi-tenant spreadsheet upload is the second tool. It now follows the checklist locally;
per-tenant upload remains available.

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

### Rows: canonical ownership of a month's rent
A row is **one rent obligation for the chosen month**, identified as:
- `invoice:<public_id>`: a non-void, non-opening-balance rent invoice with
  `period_start = month` on a lease in this property. The invoice owns the row, whichever
  lease in a renewal chain holds it.
- `lease:<public_id>`: an eligible lease with no such invoice (in its own lease or along
  its renewal chain).

**Eligibility (historical adaptation, not `generate_rent_invoices`, which only takes ACTIVE).**
A lease is eligible for month M when:
- status is ACTIVE or ENDED;
- `start_date <= last day of M` and its effective end (`min(end_date, ended_at date)` when
  ENDED, as `history._effective_end`) `>= first day of M`;
- `billed_from` is unset or M >= billed_from's month.

**Renewal deduplication (explicit).** For a chain (lease L, renewal R with `renewal_of = L`),
when both are eligible for M:
- if either has a live invoice for M, that invoice is the only row;
- otherwise one `lease:` row, for the lease running on M's first day, else the earlier one
  (same tie-break as `history._lease_for`).

**Different tenancies on one unit in one month** (tenant A leaves on the 10th, B moves in on
the 15th; not a renewal) are separate obligations, so there are two rows. This matches how
today's billing charges each active lease a full month. Proration is an open owner question,
unchanged here.

The server refuses duplicate row identities and identities outside the sheet's property and
month.

### Request
`POST .../month/preview/` and `POST .../month/`:
`property, month, send_receipts, rows: [{row, amount, paid_on, method, reference}]`, plus
`operation_id` and `review` on record.
- `amount` is the only money input. "+1/+2/+3" is a frontend shortcut. The sheet returns,
  per row, the next 3 forward months' **payable balances** (paid months skipped, already
  accounting for holes), so the frontend can fill
  `amount = this month's balance + those balances` without guessing.
- **Canonical order:** rows are sorted by row identity before planning, hashing and writing.
  Reordering the same rows is the same request.
- `send_receipts` true only when M is the current month, otherwise 400.

### Advance allocation (per row, deterministic)
Start with M's balance (zero if M is already paid: the row is advance-only). Then walk
**forward months M+1, M+2, …** for the same tenancy (lease plus renewal chain; a later month
belongs to whichever chain lease is eligible for it):
- **already paid** → skipped; it is not counted and receives nothing;
- **open or part paid** → receives up to its balance;
- **pending online collection** → the row is **refused** ("an online payment for <month> is
  being confirmed"). The walk never skips past it, and money never lands on it;
- **no invoice** (including a hole before a later billed month) → a new rent invoice is
  planned for it, at most one per (lease chain, month), never duplicating a live one;
- stop when the money runs out. The last month may be part paid.

Limits:
- forward months must lie inside an eligible lease's effective end;
- months after the current month need an ACTIVE lease;
- **the walk covers the 12 calendar months after M** (M+1 .. M+12). Paid months inside that
  window are skipped, so at most 12 months receive money besides M, fewer when some are
  already paid. This is a fixed, bounded window (revised 6 Dec after Codex review: it
  replaces "12 payable months");
- **every month, including one with an invoice that already exists, must be billed to an
  eligible lease of the chain** (inside effective dates, from `billed_from`); a month after
  the current one also needs that lease to be ACTIVE (revised 6 Dec, Codex review);
- money left after the limit or lease end is refused with the amount that fits.

**Months covered** in the UI is the list of months that actually receive money (e.g. "Dec
(rest), Feb, Mar"; Jan shown as already paid). "+2" means two more *payable* months, not two
calendar months. No earlier arrears (before M) are touched.

### Preview response and the review hash
Per row, allocations `[{month, invoice ref | "new", applied, balance_after}]` and skipped
months, plus `new_invoices` (tenant, unit, month, rent), `receipts_to_send`, and totals.
`review` = SHA-256 over the canonical, fully resolved plan: property, M, send_receipts, and for
each row its identity, the lease/invoice id of every allocation, applied amounts,
balances_after, new-invoice months/rents, paid_on, method, reference, and each allocation's
notify flag.

`review` is **optimistic state equality**, not proof that a preview happened. Record
recomputes the plan under locks and requires the same hash (otherwise 409, nothing written).
It is not signed. Authorization is always the fresh scope check on the record request itself.

### Record: reservation, locks, recheck, write
Fingerprint = canonical request (property, M, send_receipts, sorted rows, `review`). A
retry after a 409 carries a new `review`, but a 409 writes nothing, so there is nothing to
replay.
1. **Operation reservation first:** a shared helper
   `reserve_payment_operation(organization_id, operation_id)` runs
   `pg_advisory_xact_lock(key)` with a **stable** key: the first 8 bytes of
   SHA-256(`"dwella:payment-operation:" + org_id + ":" + operation_id`), as a **signed
   64-bit int**. Never Python `hash()`, which varies across processes. The namespace is
   explicit. It is a no-op off PostgreSQL. **All three operation-id writers call it first**:
   checklist, `history` (Record several months) and `record_tenant_payment` (Record payment).
   They share the persisted `Payment(organization, operation_id)` space, so a reused id
   across endpoints serializes and then replays or is refused as a mismatch. No other code
   takes these keys, so they add no cycle.
2. Replay check: earlier payments with this operation id. On a fingerprint mismatch, refuse.
   On a match, recheck scope for every earlier payment's invoice property and lease, renewal
   parents included. Any out of scope gives 403 with nothing shown.
3. **Leases:** every lease owning a target invoice, every row lease, and their renewal
   parents and children in the chain used by advances. All locked in **ascending pk**, one
   query.
4. **Invoices** of those leases for the months in the plan, locked in **ascending pk**.
5. Recompute the plan. A differing `review` gives 409.
   **Batch-wide aggregation before any write:** all rows' allocations are merged by obligation
   (existing invoice id, or planned (lease chain, month)). Rows have distinct identities, but
   two rows' advances can reach the same renewal-chain month. Any obligation owned twice, or
   receiving more than its balance across rows, is refused with both rows named. This runs in
   preview too.
6. Write. New invoice and receipt references lock the **Organization** row inside
   `next_reference`, so the org lock is taken **last**.

### Actual lock graph (to be proven, not assumed)
Today, as read in code on 6 Dec:
- `record_tenant_payment`: leases (pk) → invoices in **period/due/pk order** (not pk) →
  org (next_reference);
- `history`: leases (pk) → invoices (pk) → org;
- `record_payment` alone: invoice → org;
- lease create: org → leases;
- archive: org → property → units (and leases);
- renewal: lease → parent lease (no unit/property after 0bdf65e) → org;
- checklist: advisory(op) → leases (pk) → invoices (pk) → org.

Invoice lock order differs between paths (period vs pk). This is safe **only if** every path
holds the owning lease locks first, which serializes two paths touching the same invoices
before either locks an invoice. Exception: `record_payment` on a single invoice locks no
lease. The checklist keeps that guarantee by never locking an invoice whose lease it has not
locked. The org-first paths (lease create, archive) against lease→…→org paths are the same
pattern that passed the 5 Dec real-PG probes, but **this is a claim to test, not a
conclusion.**

### Real PostgreSQL probes (required before readiness)
Same operation_id with disjoint row sets; overlapping checklist batches. Checklist against:
history, single-invoice record_payment, record_tenant_payment with advance, renewal, archive,
lease create. Also future pending collection on an advance month. Pass: no 40P01, no
overpayment, no duplicate invoice per (lease chain, month), exactly one batch written per
operation_id.

### Notices
- Context var carries what to suppress. Rent invoices created by the checklist **never**
  send `invoice.issued`. A receipt (`payment.confirmed`) is sent only when `send_receipts` is
  true **and** the allocation's month is the current month or later. Allocations for past
  months stay quiet even in a mixed request.
- One receipt per invoice (existing model), so a row covering this month + 2 ahead with
  receipts on means up to **3 receipts** (skipped paid months get none). Preview counts exactly that. Whether to combine receipts
  stays open (owner).
- Fiscal handling unchanged: `fiscal = month >= current month`, as `history`. The audit
  `Payment.recorded_by`/operation fields are kept.
- Notices are outbox rows only (no SMTP, PDF or network inside the transaction). Verify that
  the PDF attachment is produced by the worker, not at enqueue.

### Bounds and efficiency
- Sheet: max 300 rows. Save: max 100 ticked rows **and** max 400 allocations in total.
  Above that, refuse and ask the manager to save in parts.
- GET and preview: fixed query count regardless of rows (batched leases, invoices, renewal
  parents, pending collections). Tests at 1 and 50 rows must match.
- Record: writes grow with allocations (one invoice + one payment each). Measure
  queries per allocation and assert a constant per-allocation bound.

### Tests
Advance walk: current part balance; next month already paid (skipped); unpaid month after it;
hole before a later billed month (one invoice made, no duplicate); future pending collection
(row refused); 12-forward-month cap; ended lease cannot be billed past the current month.
Rows: historical ENDED lease with early `ended_at`; `billed_from`; renewal pair with and without
an invoice (one row); two tenancies on one unit in one month (two rows); reordered rows give the same
fingerprint. Review hash changes when date/method/reference/notice flag change.
Two distinct rows whose advances overlap one renewal-chain month → refused (preview and record).
Same operation_id reused across checklist / history / Record payment with disjoint rows (real
PG probe) → one batch, the other replayed or refused.
Advisory key is identical across processes (fixed test vector).
Duplicate row identity refused, advance across renewal and lease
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
   past lease end; within the 12 calendar months after the chosen month.
   Months after the current month need an active lease.
7. **Missing invoices** (past, current, advance) are created only after the manager accepts;
   Review lists which tenants/months get a new invoice. Created quietly unless the receipt
   switch is on for the current month.

Kept as-is in this change (no owner decision needed): full-month billing per lease on a
mid-month tenant change, and one receipt per invoice. **Possible later options:** proration and
a combined multi-month receipt.

Owner said **both tools, start with the checklist**. The multi-tenant spreadsheet is
**deferred, not cancelled**; it comes after the checklist unless the owner says otherwise.

Found while planning: Record several months queued invoice + receipt notices for every month
(live since 5 Dec). Fixed in 321bc87 (`quiet_billing_notices`), not yet deployed.

## Steps (small commits)

1. Backend: shared row check refactor in `history.py` (no behaviour change; existing
   `test_history.py` must stay green).
2. Backend: month sheet GET + query-count test + scope tests.
3. Backend: preview/record + all-or-nothing, replay, scope, lock-order, part-payment tests.
4. Figma frame for the drawer (desktop + 390px) for review before frontend.
5. Frontend drawer + Node tests for row state/validation.
6. Real-PostgreSQL probes (list above) and full backend suite.
7. Browser pass on scratch data (desktop + narrow), then PR. No push/deploy without the owner.

**Review checkpoint:** third Codex plan pass (6 Dec) gates recorded above; next is implementation. This
is not a deploy authorization.
