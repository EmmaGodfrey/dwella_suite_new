# Long-stay performance review — 10 December 2026

Scope: long-stay changes plus representative existing manager, tenant and platform
list endpoints. Measurements use synthetic local SQLite data. This is a query and
resource review, not a production load or latency certification.

## Confirmed findings and changes

1. Adding charge schedules to document fingerprints initially caused one schedule
   query per document: 7 queries for one document, 31 for 25. Document lists now
   prefetch schedules once, retain binary payload deferral, and use **7 queries
   for both sizes**. Portal document reads use the same batch strategy.
2. Monthly history initially loaded charges even when every invoice already
   existed. It now loads schedules only for unbilled leases. The existing
   1-versus-36-month probe retains **2 queries at both sizes** when all invoices exist.
3. Invoice generation now reads and locks at most **50 leases per batch**, uses
   a captured upper ID and keyset cursor, and loads relevant charge schedules once
   per batch. It does not build a growing list of every lease ID or lazily read each
   lease's organization. Provider callbacks remain outside the batch lock transaction.
4. Bed creation uses one validated batch. **1 and 50 beds each require 14 queries**,
   including capacity checks and locks. Imports retain one ordered batch of property
   locks and bulk inventory reads/writes.
5. Lease unit selection previously loaded only the first 200 available units,
   hiding later inventory. It now searches on the server, debounces input and
   returns at most 50 matches. Room search and history lists are also bounded.
6. Every main screen was included in the initial frontend bundle. Lazy screen
   imports reduce its largest entry chunk from **1,634.25 to 882.81 kB** (46%);
   gzip falls from **457.35 to 257.04 kB** (44%). Shared chunks are additional;
   these figures are not a claim about total transfer on every route. A local
   Suspense boundary preserves the app shell while the selected screen loads.
7. Rental and document settings now share one canonical organization query; browser
   reload verifies one organization request for both sections. Bed previews no longer
   invalidate any cache. Confirmed writes invalidate their relevant domains rather
   than refreshing accounts and every rental screen. Property requirement changes
   invalidate tenant/portal metadata so cached forms cannot retain old rules.

## Current list measurements

Queries at page size 1 / 25, with identical fixture and permissions:

| Endpoint | Queries |
|---|---|
| Properties; units | 4 / 4 each |
| Tenants, including accommodation details and requirements | 6 / 6 |
| Leases | 5 / 5 |
| Maintenance requests | 4 / 4 |
| Document versions | 7 / 7 |
| Signed originals | 4 / 4 |
| Tenant portal leases; maintenance | 7 / 7 each |
| Tenant portal invoices | 8 / 8 |
| Platform users | 5 / 5 |
| Platform workspaces | 4 / 4 |
| Platform audit events; outreach contacts | 3 / 3 each |

Unit lists also retain 4 / 4 queries at 1 / 50 rows. Ungrouped unit import preview
retains 2 / 2 queries at 1 / 50 rows. Monthly-charge list and tenant extension
regressions independently require flat query scaling at 1 / 50 rows.

## Reproduction and limits

- `apps/common/test_backend_efficiency.py`: fourteen existing list probes, binary
  deferral and current authorization checks. Synthetic SQL evidence is written to
  ignored `output/audit-query-measurements.json`.
- `apps/properties/test_inventory.py`, `test_bed_batches.py`,
  `apps/tenants/test_rental_profiles.py`, and `apps/billing/test_monthly_charges.py`:
  inventory/import and new-profile/charge query regression coverage.
- `apps/billing/test_history_review.py`: 36-month existing-invoice budget.
- `apps/billing/test_monthly_charges_concurrency.py`: real PostgreSQL races for
  duplicate charges and generation versus a locked charge update; SQLite skips these.
- `npm run build`: size evidence; `node --test`: frontend behavior checks.

Financial totals remain exact decimals, pending collections remain unpaid, scope
checks remain live and issued financial/document evidence is retained. No broad
cache, dependency, provider change or data deletion is part of these optimizations.
PostgreSQL and browser/release validation are recorded separately in the release
evidence. Production latency, query plans at customer scale, SMTP/provider timings
and long-running worker throughput need deployment metrics before further claims.
