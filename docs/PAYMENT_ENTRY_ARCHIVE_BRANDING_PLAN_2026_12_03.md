# Payment entry, property archive and white-label documents (3 Dec 2026)

Status: PLAN ONLY. Nothing implemented. Owner decisions are listed at the end.
Origin: manager feedback after two weeks on Dwella, plus the owner's follow-up.

## 1. What the code does today (verified 3 Dec)

- **Record payment** exists only as a button on an open invoice
  (`InvoiceDetail.jsx`, shown when `owing` and the user can manage billing). The
  Receipts, Payments and Billing pages have no entry point. The Receipts empty
  state says "Record a payment on an invoice".
- **Backdating already works.** `RecordPaymentDrawer` has a required "Date paid"
  that accepts any past date; only future dates are refused
  (`RecordPaymentSerializer.validate_paid_on`).
- **Advance payments are refused.** `billing/services.py::record_payment` rejects
  `amount > invoice.balance` ("Only X is still owed on this invoice").
- **Invoice generation is capped** at this month and next month
  (`GenerateInvoicesSerializer`). So "two months in advance" can mean at most the
  current and the next invoice exist.
- **One payment = one invoice = one receipt number.** `Payment.invoice` is a
  PROTECT foreign key; fiscal (ZRA) receipts hang off payments.
- **Property delete**: the API allows admins to DELETE a property
  (`PropertyViewSet.admin_only_actions`). Units cascade, but leases, invoices,
  maintenance requests and others are PROTECT. No `ProtectedError` handling was
  found in project code, so deleting a property with history most likely returns
  a server error (not reproduced). There is no delete or archive control in the
  frontend. `management_status = archived` exists but nothing treats it
  specially.
- **Branding**: backend Phases 1-2 are built and committed locally (logo upload,
  accent, footer note, signatory, snapshot + PDF rendering). There is no settings
  screen, so no workspace can set a logo yet. "Dwella" still appears in document
  footers ("Issued via Dwella", "Generated via Dwella"), PDF author metadata, the
  invoice line "sign in to Dwella", and signing emails.

## 2. Record payment from Receipts, with advance payments

### 2.1 Entry point
- **Record payment** button on Receipts (and the same on the tenant profile
  later). It opens one drawer: pick tenant (search) -> their open invoices appear
  -> amount, date received, method, reference, notes.
- Label the date "Date received" and keep it editable, so arrears can be
  backdated. Show a hint when the date is before the invoice period.

### 2.2 Allocation (the advance-payment rule)
- New service `record_tenant_payment(tenant, amount, method, paid_on, ...)`.
- Allocates **oldest due first** across the tenant's open invoices. It creates one
  `Payment` per invoice it touches, tied together by a shared `batch_id`, so
  each invoice keeps its own receipt number and fiscal receipt. No change to the
  one-payment-one-invoice rule.
- The manager can override the allocation (tick which invoices, edit amounts).
- Money beyond all open invoices: **recommended phase 1** is to offer "Create
  next month's invoice and apply the rest" (uses the existing generator, so it is
  limited to next month). Anything still left is refused with a clear message.
  No stored credit balance in phase 1.
- **Alternative (phase 2 if needed):** a tenant credit ledger applied when the
  next invoice is generated. More flexible, but it is a new money balance that
  touches statements, reports and refunds, so it needs its own design.
- Never allocate past the lease end date.

### 2.3 Safety (money)
- Lock the tenant's invoices in a fixed order (`due_date`, `pk`) with
  `select_for_update`; recompute balances inside the lock; idempotency key per
  submit so a double click cannot pay twice.
- Receipts and notifications are sent after commit, never inside the lock.
- Backdated payments change past collection reports and statements: record both
  `paid_on` (what the receipt shows) and `created_at`/`recorded_by` (audit). Warn,
  do not block, when the date falls in a month already reported.
- Tests: exact allocation maths, two-month split, over-allocation refused,
  concurrent submit, void invoices skipped, pending online collection on an
  invoice blocks allocation to it, query count flat for 1 vs 30 invoices.

## 3. Bulk record: many months for one tenant

Clarified 4 Dec: the bulk case is **one tenant, several months** (catching up
arrears, or "paid October to December"), not many tenants for one month.

- Entry: **Record several months** on the tenant (and from the Receipts drawer
  after picking a tenant). It shows a month-by-month list for that tenant's
  lease, oldest first.
- Each row: tick, month, invoice reference, balance, **amount** (defaults to the
  balance, editable for part payments) and **date received** (defaults to a
  shared date, editable per row so each month can be backdated to when it was
  really paid). Method and reference are shared, with a per-row override.
- Shortcuts: "Select all unpaid", "Paid up to <month>" (ticks the first N rows),
  "Use one date for all" or "Use each month's due date".
- **Months with no invoice yet** (common for old arrears): shown as greyed rows
  with "Create invoice and record". This reuses the existing invoice generator
  for that tenant and month. Past months are allowed. Rows past the lease end are
  not offered. Future months stay limited to next month.
- Submit once, with a cap (proposed 36 rows). One invoice query, validated per
  row, one transaction per invoice, so a bad row does not undo the others. The
  response reports each row; failed rows stay on screen to fix.
- Each invoice gets its own receipt number with its own date. All share one
  `batch_id` and one audit event.
- Receipts to the tenant: a "send receipts" switch, **default off for backdated
  rows** so catching up old months does not send many messages. Default on when
  all dates are today.
- This is the same allocation engine as 2.2. The difference is that the manager
  chooses the months and dates explicitly instead of letting a single amount
  flow oldest-first. Build the engine once and give it two front ends.
- Tests: per-row dates and amounts, part payments, generate-then-pay for a missing
  month, lease-end guard, partial failure, idempotent retry, scoped manager,
  query count flat for 3 vs 36 rows.

## 4. Property and unit: edit, archive, delete

Rule agreed with the owner: **no hard delete when anything is connected; archive
instead; hard delete only when the property is empty.**

- **Connected** means any of: lease (any status), invoice, payment or proof,
  deposit entry, maintenance request, inspection, or generated document linked to
  the property or its units. One service function `property_connections(property)`
  returns counts per kind; the same function backs the API and the UI.
- **Delete** (admin only): allowed when nothing is connected (units with nothing
  attached go with it). Otherwise `409` with the counts and a plain message; no
  server error. Confirm by typing the property name.
- **Archive**: sets `management_status=archived` and `is_active=false`. Archived
  properties and their units are hidden from lists, dropdowns and new
  lease/invoice flows; history, reports and statements keep them (with an
  "Archived" label). **Restore** reverses it. Archive is refused while an active
  or signed-upcoming lease exists: end or move the lease first (decision below).
- Same rules for units (delete when empty, archive otherwise).
- UI: a "Danger zone" section in the property and unit edit drawers that shows
  what is connected and offers only the allowed action. Add a default
  "Archived" filter to the property list.
- Everything is audited. Property-scoped managers cannot delete or archive;
  admins only.
- Tests: each connection kind blocks delete; empty property deletes; archive hides
  but reports still include history; restore; lease guard; 409 not 500; scope.

## 5. White-label documents and the logo screen

### 5.1 Finish the logo/branding screen (existing Phase 3)
- Figma frames first (Settings > Business > Documents), then the drawer: logo
  upload and preview, accent presets plus custom hex with contrast warning,
  footer note, lease signatory, and the new switch below. Live A4 preview using
  the existing paper-preview styles; `AgreementDraft.jsx` and the invoice preview
  show logo and accent.
- Page guide step; update Handy knowledge `08-settings-and-account-help.md`.

### 5.2 Removing Dwella from documents
- New workspace setting `show_dwella_credit` (default on). When off:
  - footer becomes the landlord footer note plus reference/version only (no
    "Issued via Dwella" / "Generated via Dwella");
  - PDF `author` metadata uses the workspace name;
  - the invoice line "Pay online: sign in to Dwella" becomes "Pay online: sign in
    to your tenant account" (payment still works through the same portal).
- Stored in the snapshot only when set to off, so existing fingerprints do not
  change. Issued documents keep their original look; new versions pick it up.
- Applies to invoice, receipt, statement and lease PDFs, and to WhatsApp-sent
  copies (same renderer).
- **Honest limits**: emails still come from Dwella's sending address, signing
  emails mention Dwella in the subject, and WhatsApp messages come from Dwella's
  number. Emails can show the landlord logo and name (existing Phase 4 item), but
  the sender stays Dwella. Do not promise full white-label.
- Gating (decision below): tie hiding the credit to a plan feature in
  `apps/subscriptions/catalog.py`, or allow it on every plan.

## 6. Order of work (small commits, feature branch)

1. Property archive/delete service, API (409s), tests. No UI.
2. Property and unit danger-zone UI.
3. `record_tenant_payment` allocation service and tests (no UI).
4. Receipts "Record payment" drawer using it.
5. Tenant multi-month drawer and endpoint (section 3).
6. Document branding Figma, then settings drawer (5.1).
7. `show_dwella_credit` setting and renderer changes (5.2).

Each step: `manage.py check`, `ruff`, focused tests, then the full suite once at
the end; frontend production build and a browser pass; deploy to TEST and check a
real invoice, receipt and statement with and without a logo. Production only on
explicit approval. Payments work follows the existing rule that Claude builds and
Codex reviews.

## 7. Decisions needed from the owner

1. **Surplus beyond open invoices**: phase 1 "generate next month and apply, then
   refuse the rest", or build a tenant credit ledger now?
2. **Receipts for an advance payment**: one receipt per invoice (recommended,
   matches ZRA receipts), or one combined receipt?
3. **Receipts for backdated catch-up rows**: default off (recommended) or on?
4. **Archive with an active lease**: refuse (recommended) or allow and keep the
   lease running?
5. **Hiding "Dwella" on documents**: every plan, a paid plan only, or never? And
   should the default for new workspaces stay "show"?
6. **Remaining branding decisions from 27 Nov** (accent presets, whether unsigned
   drafts pick up new branding, workspace-level only for beta) stand as
   recommended unless you say otherwise.
7. **Backdate guard**: warn only when the date is in a reported month, or require
   a reason for backdating more than N days?
