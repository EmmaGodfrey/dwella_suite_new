# Student housing and a general workspace profile (4 Dec 2026)

Status updated 10 Dec: Phase A (TPIN companies-only, Student ID type) is included in main e3515e8 and now live in TEST (test-v2026.12.10.1, deployment and live checks passed). Phases B-D remain PLAN ONLY. The [long-stay property plan](LONG_STAY_PROPERTY_PLAN_2026_12_10.md) extends this proposal to whole properties, flats, rooms, beds and commercial units and provides the current delivery sequence. Owner decisions below remain in effect; the 10 Dec plan clarifies recommendations and open questions. TEST is caught up with main before feature work.
Origin: students rarely have a TPIN, and some have no NRC or billing address, so
Dwella's "complete tenant details" rule blocks invoices and receipts for them.

## 1. Decisions already made by the owner

- **TPIN is required for companies only.** Individuals never need one, whatever
  their identity document. (Optional and validated as 10 digits if entered.)
- Identification (NRC, passport, **student ID** or other) is **still required**
  for individuals before documents and leases (decision 1 below).
- A **student housing setting**, applied per property (see section 6), is the direction,
  built so other settings can be added the same way.

## 2. What exists today (verified 4 Dec)

Single source of the rule: `backend/apps/tenants/details.py`
(`tpin_required`, `missing_details`, `require_document_details`,
`receipt_missing_details`). It is hard-coded, and **mirrored by hand** in
`frontend/src/shared/tenantDetails.mjs`.

Who calls the rule (all must keep working):

| Area | Where |
|---|---|
| Tenant API `missing_details`, list masking | `tenants/serializers.py` |
| Tenant portal profile + receipt details form | `portal/serializers.py`, `Portal/ReceiptDetails.jsx` |
| Receipt `missing_details` (grandfathered by `document_requirements_since`) | `billing/serializers.py`, `portal/serializers.py`, `tenants/details.py` |
| Block invoice / lease document issue | `documents/services.py` (x2), `leases/services.py` |
| WhatsApp invoice/receipt PDF | `notifications/whatsapp/documents.py` (uses `LABELS`) |
| Email PDF attachment fallback | `notifications/notice_documents.py` |
| Imports (tenants, tenancies) incl. "missing details" warnings and CSV hint text | `imports/importers.py`, `imports/tenancies.py`, `imports/spreadsheets.py`, `ImportDrawer.jsx` |
| Frontend drawers/pages | `TenantDrawer.jsx`, `Tenants/index.jsx`, `LeaseDocuments.jsx`, `CompleteTenantDetails.jsx`, `PaymentReceipt.jsx`, `Receipt.jsx` |
| ZRA invoices | `integrations/smart_invoice.py` already sends `custTpin or None` (optional) |
| Document snapshots / PDF | `documents/snapshots.py` stores `tenant_tpin`; PDF skips an empty TPIN line |
| Handy knowledge and assistant | `docs/handy-agent-knowledge/03-tenants-and-leases.md`, `08-...`, tenant-creating actions |
| Tests asserting the old rule | `tenants/test_details.py`, `tenants/test_document_details.py`, `notifications/test_whatsapp_documents.py` (~l.142), `notifications/test_notice_documents.py` (~l.49), `imports/test_tenancies.py` (~l.138), `portal/test_profile_details.py`, `shared/tenantDetails.test.mjs` |

Structural limits that matter for student housing:

- **One active lease per unit** (`one_active_lease_per_unit`). A shared room with
  four beds only works if each bed is its own Unit.
- **Plan limits count units** (`Resource.UNITS` in `subscriptions`). Bed spaces as
  units would count against the K350/K650/K900/K1,100 unit tiers. Pricing owner
  decision.
- **Billing is monthly** (`Invoice.period_start`, `rent_due_day`, one rent
  invoice per lease per month). Students often pay per term or per academic year.
- **Tenant phone is unique per workspace** and is the mobile-money/WhatsApp
  address. A parent paying from their own phone is a different person from the
  tenant record.
- `Tenant.IdentityType` is NRC / Passport / Student ID / Other. `identity_country` defaults
  to ZM.

## 3. Design: a requirements engine plus a workspace profile

### 3.1 Two ideas, kept separate

1. **Requirement rules as data, not code.** Replace the hard-coded lists in
   `details.py` with a small registry: for each tenant field, a rule saying when
   it is required ("always", "company only", "individuals unless ...", "never").
   One function `requirements_for(tenant, profile)` returns the required field
   list; `missing_details` and every caller above stay as they are and just use
   it. Labels stay in one `LABELS` map.
2. **A workspace profile that selects and tunes rules.** A new, typed,
   registry-validated settings object on `Organization`, not free-form JSON.

### 3.2 Workspace settings registry (the generalising part)

- New `apps/organizations/profile.py` holds a registry: each setting has a key,
  type, allowed values, default, owner module and one-line description. Example
  keys: `housing_profile` ("standard" | "student"), `tenant_requirements`
  (per-field "required" | "optional" overrides, within allowed floors),
  later `billing_cycle`, `academic_terms`, `vocabulary`.
- Stored as one `Organization.profile` JSON column (default `{}`), validated
  against the registry on every write, so unknown keys or bad values are
  refused. Reading applies defaults, so adding a setting needs no migration.
- One admin-only endpoint `GET/PATCH /organizations/<id>/profile/`, audited
  (`organization.profile_changed` with before/after), and the resolved profile
  is also returned in the existing workspace/user payload the frontend already
  loads, so the app reads one source.
- Presets are just named bundles of defaults. Choosing "Student housing" sets
  its defaults; the admin can then adjust individual fields. Nothing is hidden
  behind the preset name in code: callers read the resolved values.
- Hard floors that no preset can relax: full name and phone number for every
  tenant; TPIN, company registration and representative for companies.
- **Single implementation for the frontend.** The API returns the resolved
  required-field rules (or the tenant's own `missing_details`, which the server
  already computes). `tenantDetails.mjs` stops mirroring the policy by hand and
  takes the rules as an argument. This removes the drift risk that already
  caused the foreign-passport bug.

### 3.3 Student preset: what changes by default

| Item | Standard workspace | Student preset |
|---|---|---|
| TPIN (individuals) | optional (global change, all workspaces) | optional |
| Identity document | required | required; types NRC / Passport / **Student ID** / Other |
| Billing address | required | optional, falls back to the unit's address on documents |
| Guardian / sponsor | hidden | name, phone, relationship, optional |
| Institution, student number | hidden | optional extra fields |

Extra fields: guardian name, phone and relationship as real columns (they are
queried, messaged and may pay); institution and student number in a small
validated `Tenant.extra` JSON so new fields do not need a migration each time.

### 3.4 Grandfathering rule (do not break issued documents)

`document_requirements_since` already stops new rules from blocking old
receipts. Relaxing a rule never blocks anything. If an admin makes a field
**stricter**, record `Organization.requirements_changed_at` and treat it like
`document_requirements_since` (documents for payments before it are not
re-flagged). Store the resolved requirement set in the document snapshot only
when it differs from the default so existing fingerprints do not change.

## 4. Phases (small commits, feature branch)

### Phase A: relax the rule everywhere (small, do first)
- `tpin_required` -> companies only; backend `details.py`, frontend mirror,
  hint text in `TenantDrawer`, `ReceiptDetails.jsx` copy, import hint text.
- Add `student_id` to `IdentityType` (migration with choices only). Identification
  is still required.
- Update the tests listed in section 2; add tests: individual with NRC and no
  TPIN is complete; company without TPIN is incomplete; invoice, lease,
  WhatsApp and email documents issue without a TPIN; import row without a TPIN
  is not flagged.
- Handy knowledge `03-tenants-and-leases.md` and `08-...`, page-guide wording.

### Phase B: requirements engine + workspace profile (backend)
- Registry, `Organization.profile` migration, endpoint, audit, preset bundles,
  `requirements_for`, grandfathering field.
- Tests: registry rejects unknown keys and floors; every caller in section 2
  uses the resolved rules; admin-only; scoped manager and tenant refused;
  snapshots unchanged for standard workspaces; query count for tenant list
  stays flat (profile loaded once per request, not per row).

### Phase C: profile screen and tenant form (frontend, design-first)
- Figma frames, then Settings > Business > "Housing type" drawer: pick Standard
  or Student housing, see exactly which requirements it changes, adjust
  individual fields.
- Tenant drawer reads the resolved rules from the API; shows guardian and
  student fields only when the profile enables them.
- Production build, Node checks, browser pass at phone and desktop.

### Phase D: student operations (separate decisions, later)
1. **Beds and rooms.** Keep "one bed = one unit" for now (works with existing
   constraints and imports). Add a room label or group so four beds read as one
   room, and a bulk "add beds" helper. Pricing owner decision on bed spaces
   counting as units.
2. **Term and annual billing.** A lease billing cycle of monthly / per term /
   per year, with term dates in the profile. This touches the invoice
   generator, late fees, reminders, `billed_from` and reports, so it needs its
   own plan.
3. **Guardian / sponsor.** Notify and let a sponsor pay (payer is not the
   tenant). Needs exact-number consent for a third party, which the phone
   consent model already supports, and a payer field on collections.
4. **Academic cycle.** Bulk end and renew leases at term end, vacation
   retainers, deposits per academic year.

## 5. Risks and dependencies not to miss

- **Dual implementation drift** (backend vs `tenantDetails.mjs`): remove by
  moving policy to the API in Phase B/C.
- **Existing "incomplete" tenants** become complete after Phase A. Documents
  previously blocked can now be issued; that is intended, but check the Tenants
  "missing details" list filter and any saved counts on the dashboard.
- **Third-party personal data** (guardian name and phone): collect only when the
  preset enables it, mask in list views like national ID, include in the
  privacy policy and the data-export/deletion flow.
- **Imports**: column list and hint text change; keep old CSVs working.
- **Handy and the assistant**: any action that creates or edits tenants must
  use the same resolved rules, not a copy.
- **Documents**: a tenant with no address needs a defined fallback so the PDF
  header is never blank.
- **Pricing**: bed-per-unit billing counts toward plan tiers (decision 4).
- **Worktree**: unrelated uncommitted changes exist (Handy, deploy, the phone and
  network work). Commit this work separately and leave them untouched.
- Normal release flow: focused commits, full backend suite, frontend build,
  TEST deployment check with a real student-style tenant, production only on
  explicit approval.

## 6. Owner decisions (answered 4 Dec)

1. **Identification stays required** for individuals before documents and leases
   (NRC, passport, **student ID** or other). Only the TPIN is dropped for
   individuals. Phase A therefore adds the Student ID type and does not relax
   the identity-number rule.
2. **Billing address:** optional with a fallback to the unit's address on
   documents. Delivered with the student profile (Phase B/C), not Phase A.
3. **Profile scope: per property**, with a workspace default. One landlord can
   run flats and a hostel together. Resolution: the tenant's lease -> unit ->
   property decides; tenants without a lease use the workspace default (with an
   optional housing-type choice on the tenant form); a tenant renting in both
   kinds gets the more relaxed requirements; each document uses its own
   property's profile.
4. **Beds are units.** A unit is a bed space (1A, 1B, 1C, 1D in one room). Beds
   count as units for plan tiers. Room grouping is a later nicety.
5. **Vocabulary ("Student/Resident"): not wanted.** Dropped from the plan.
6. **Order:** start Phase A now, then B-C, then Phase D items one by one.
