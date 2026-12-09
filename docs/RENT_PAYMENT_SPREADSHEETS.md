# Import rent payments

Implemented locally on 8 December 2026. Entry point: **Receipts → Import rent payments**.

Upload CSV or XLSX with one payment per tenant, unit and month, up to 100 rows and 1 MB.
Download the blank CSV template from the import form. Excel users must keep NRC and Phone
columns as Text; formulas, macros, external links and multiple worksheets are refused.

| Column | Required | Meaning |
| --- | --- | --- |
| NRC | NRC or Phone | The tenant's full Zambian NRC, e.g. `123456/10/1`. Formatting separators are ignored. |
| Phone | NRC or Phone | Their saved phone number; local Zambian and international formats are accepted. |
| Property | When ambiguous | Exact property name, ignoring letter case. |
| Unit | When ambiguous | Exact unit name, ignoring letter case. |
| Month | Yes | Rent month, e.g. `2026-11` or `Nov 2026`. |
| Amount | Yes | Amount received in ZMW, greater than zero, at most two decimal places. |
| Date paid | Yes | Actual payment date, no later than today. |
| Method | Yes | Cash, mobile money, bank transfer, card or cheque. |
| Reference | No | Up to 80 characters. |
| Notes | No | Up to 2,000 characters. |

NRCs are not unique in the tenant model. A duplicate NRC needs a phone number to identify
one tenant. When both NRC and Phone are entered they must match the same tenant. Tenant
names and internal lease IDs are not matching keys. Lookups only search tenants and leases
visible in the current workspace and assigned properties; a missing or ambiguous match is
refused without exposing hidden records. A tenant with several units needs Property/Unit.
If those still leave unrelated leases ambiguous, use the specific invoice instead.

Upload only reads the file. Review shows the resolved tenant, property, unit, month, amount,
date, payment method, existing or proposed invoice, and balance remaining. Correct a row
inside the form or replace the file. Editing invalidates the review. A bad row prevents the
entire batch from recording. Missing rent invoices are created only when the reviewed batch
is accepted. Each row creates one receipt; no invoice or payment notices are sent to tenants.
Existing fiscal rules still apply to current/future invoices.

Months must fall inside signed/ended lease dates, respect early termination and billing
start, and be no later than next month. Full-month billing is unchanged. Duplicate tenant,
unit and month obligations, overpayments, already-paid invoices and pending online payments
are refused. The month checklist remains the tool for advances spanning coming months.

The API requires a review hash and operation UUID to record. It reserves the operation
before replay lookup, locks leases in primary-key order then invoices in primary-key order,
recomputes the plan and refuses changed state with HTTP 409. Record is atomic. An identical
retry returns the earlier receipts after checking current property access. A reused operation
with different details is refused across spreadsheet, checklist and existing payment tools.

Endpoints under `/api/v1/billing/payments/history/bulk/`: `file/`, `preview/`, `record/` (POST).
All use the existing response envelope, permission classes, file reader and billing services.
No schema migration or dependency was added.

Validation on 8 December 2026: full SQLite backend suite 2,148 passed / 65 PostgreSQL-only
skipped; targeted PostgreSQL 16 suite 71 passed, including 16 new spreadsheet concurrency
cases and existing checklist races; 81 frontend tests and production build passed. Preview
query-count regression compares one and fifty rows. Fictional Chrome checks covered CSV and
XLSX recording, unknown NRC correction, stale review refusal/retry, review focus/visibility,
and 390px layout. These changes have not been deployed.
