# Long-stay properties, rooms and bed spaces

Date: 10 December 2026. Status: the full long-stay implementation is built on `feature/long-stay-properties`: inventory, rental requirements, optional tenant accommodation details, frontend forms, monthly extras and Handy actions. Full-suite, PostgreSQL and browser validation are in progress. This feature has not yet been deployed.

This extends the [4 December student housing plan](STUDENT_HOUSING_AND_WORKSPACE_PROFILE_PLAN_2026_12_04.md). Where they differ, this document is the current proposal. The owner's earlier identification, TPIN and per-property decisions remain in effect. The owner requested that TEST first catch up with main, and that this feature go to TEST before production. Production promotion requires a separate instruction.

## 1. Agreed product direction

- Prioritise long stays: houses, flats, rooms, boarding houses, student accommodation and commercial spaces. Short stays such as lodges are a later target.
- A property is the managed location. A unit is a space offered under an individual rental agreement. A lease is the contract connecting that unit and its tenant over time. Units persist between tenants.
- A unit can represent a whole house, flat, room, bed space, shop, office or other rented space. A room let under one agreement is one unit; four separately let beds are four units.
- Keep the shared property -> unit -> lease model and one active lease per unit. Keep existing tenant vocabulary.
- Owner clarification, 10 December: keep monthly rent and payments covering months in advance (for example, two months). Separate academic-term billing is not wanted for this scope. Whether a lease should enforce a minimum number of months paid ahead is a separate detail to agree; the two-month example is not a universal rule.
- Owner addition, 10 December: retain security deposits and support optional separate monthly charges, such as utilities, billed alongside rent. These apply to any suitable property, not just student accommodation.
- One workspace can manage different property arrangements. Property settings override workspace defaults.
- Separately let beds count as units for plan tiers, as previously agreed. A grouping record must not count as an additional unit.

The concrete schema, initial presets, conversion rules and phase boundaries below are recommendations for implementation, not additional owner decisions.

## 2. Current baseline and practical limits

The following describes the pre-feature baseline; the execution checklist records
what this branch adds.

Source baseline: main/develop and live TEST e3515e81791f52aa6494bc3275af7c6bf51a084e. TEST catch-up release test-v2026.12.10.1 completed successfully via CI48573108593 on 10 December. All four checks passed; 1,893 deployed source files match, all nine TEST services are running/healthy, migrations are current and public app/assets/health/protected routes/schema pass. TEST data, financial totals, source configuration and operational switches were preserved; all 29 non-TEST container identities are unchanged. Release evidence and protected rollback locations are recorded in shared memory. This is a source catch-up, not a copy of production data.

- Property types currently describe apartment, house, commercial, mixed use or land. They do not describe how space is rented.
- Unit has its own rent, occupancy, bedroom/bathroom fields and name, but no kind or room grouping.
- Lease has one tenant, one unit and monthly_rent. Database constraints guard open/active leases; renewal handling is already separate. Do not weaken those constraints.
- Student ID and companies-only TPIN are already in main. Property-level requirements and address fallback are not yet built.
- Billing generation is monthly. Use months paid in advance for students too; the existing history/checklist tools already support recording advance payments, subject to their current eligibility and review rules.
- Tenant phone is unique per workspace. A parent's phone must not replace the student's identity/contact to represent a payer.
- Subscription resource checks count stored Unit records, including archived records. The code explicitly distinguishes this capacity safeguard from a final billable-unit definition. Preserve that distinction during this work.

## 3. Keep four independent concepts

| Concept | Purpose | Examples |
|---|---|---|
| Physical property type | What the location is | House, apartment building, commercial, mixed use, land |
| Property operating preset | Useful defaults and relevant fields | Residential, boarding/student, commercial, custom |
| Unit kind | What the tenant rents | Whole property, flat, room, bed space, shop, office, land/plot, other |
| Lease billing schedule | When charges become due | Monthly rent, with payments covering one or more months in advance |

Presets must not force all units to have the same kind. A boarding property can contain two separately let beds in Room 1 and one whole-room rental in Room 2. A mixed-use property can contain shops and flats. Unit kind must not change identity requirements, billing frequency or lease terms implicitly.

## 4. First release: explicit inventory, fixed arrangement

### Property and unit data

- Add a validated operating preset override to Property, with a workspace default. Keep the existing physical property_type compatible. A typed settings registry should validate allowed keys and values; do not build a general rules language.
- Add unit_kind to Unit. Existing units default to an explicit `unspecified` compatibility value: do not guess flat/room/bed from names or property types. They remain usable and need no bulk re-entry.
- Add a small physical room group model, scoped to organization and property, with a stable ID and room name unique within the property. Unit has an optional room_group reference. It is a container, not independently rentable inventory, and has no independent rent, lease or subscription count.
- Keep grouping limited to rooms for this release; wings, floors and buildings can follow measured demand. Bed units use room grouping; whole-room units may also reference their room. All references must stay in the same property and workspace.
- Make bedrooms/bathrooms optional or clearly contextual in forms for beds, shops and land. Do not copy shared room facilities to every bed and then sum them as separate facilities in reports.
- Existing property-wide unit names stay unique. Use names such as `Room 1 - Bed A` to preserve current imports and Property+Unit lookup. Grouping adds context; it does not replace stable unit IDs or names.

### Rental arrangement and double letting

For each physical room, the first release supports either one rentable room unit or separately rentable bed units. Do not offer the parent room and its beds as simultaneously selectable rental inventory.

- Validate the room arrangement on every write path, including API, imports, bulk create and assistant actions, using one shared service.
- Serialize competing inventory changes by locking the physical room group. Validate linked unit/property/workspace records server-side. Preserve existing lease locks and constraints with consistent lock ordering.
- Reject rearrangement while affected inventory has an open draft, awaiting-signature or active lease, a reserved occupancy state, or other live hold. Follow existing renewal protections. A draft is already a hold in the current product.
- Initially refuse changing an established room's rental arrangement through ordinary edit. Return a clear instruction to end/release the affected agreements and use a future reviewed conversion flow. Metadata correction must not silently repartition occupied inventory.
- Grouping several unrelated units must not create a way to bypass existing availability or subscription limits. Archiving/restoring a group must not implicitly alter its units; use existing unit/property archive behavior.

Later whole-room/bed switching needs a dedicated conversion preview and atomic service: inspect holds and renewals, preserve history and documents, identify replacement inventory and explain capacity/pricing effects. Archived replacement records still consume current resource capacity; no promise that conversion leaves subscription usage unchanged until that policy is agreed.

### Group occupancy and contracts

One whole-room lease can have one tenant as today. Recording several occupants, joint signatories or joint liability is separate scope. Do not create several active leases on the same whole-room unit to represent its occupants. If occupants each have their own rental agreement, model separate bed units instead.

## 5. Requirements and student information

Build the shared requirements engine from the earlier plan, with these clarifications:

- Resolve the workspace defaults plus property overrides. For a document, lease or payment, use its exact property context; never let a relaxed student property bypass another property's document requirements.
- A tenant summary can retain the agreed more-relaxed view across their relevant current properties. Label this as a summary, and return context-specific missing fields for each action. Historical ended leases must not permanently relax current requirements. Define relevant open leases once and test draft, renewal, no-lease and mixed-property cases.
- Tenant-only records without a lease use workspace defaults. Do not add an arbitrary student toggle to the global tenant record as a competing policy authority.
- Keep full name, phone and individual identification required; companies still require TPIN and company/representative details. Individuals' TPIN stays optional everywhere.
- For student properties, allow missing personal billing address with a document snapshot fallback to the property's address plus the unit identifier. Do not overwrite the tenant's personal address field. Tenant-only actions without a property cannot invent this fallback.
- Return resolved rules and missing fields from the API. Remove the frontend's duplicated policy. Update list filters, portal, imports, issuance, email/WhatsApp documents and assistant paths together.
- Keep issued document snapshots immutable. Track effective requirement changes for workspace defaults AND property overrides, and preserve existing receipt grandfathering. Tightening one property must not reflag old documents from another property. Snapshot the effective property address and rules for newly issued versions without rewriting existing fingerprints.
- Student institution/number and sponsor name/phone/relationship are optional validated fields in a one-to-one `TenantAccommodationDetails` record linked to the normal tenant. No StudentTenant subtype or sponsor account is created. Recording a contact authorizes no messages, portal access, signatures or payments.

## 6. Manager experience

- Workspace settings select default operating/requirements settings. Property setup/edit can inherit or override them, showing effective values and the practical changes before saving.
- Unit drawer asks what is rented and optionally its room. A bed workflow supports creating a bounded number of beds with a preview of generated names and unit usage before confirmation. Default to a conservative maximum of 50 per operation, subject to existing import/capacity limits.
- Property detail keeps the existing list and adds room grouping/filtering where useful. Show occupied/vacant bed counts separately from room counts. Four occupied beds mean four rented units in one physical room.
- Lease creation selects the rentable unit. Include room context on selection, agreements and receipts where needed. No new student-only tenancy screens.
- Reuse purchased template components, existing drawers and TanStack Query hooks in Services. Review relevant Dwella UI skills and Figma designs before frontend implementation.
- Backward-compatible imports accept existing sheets unchanged; new optional kind/room fields get row-level errors and preview. The existing payment spreadsheet's Property+Unit matching continues to work unchanged. A bounded add-beds operation should be atomic and report actual created unit count.

### Monthly extra charges and security deposits

Business requirement added by the owner on 10 December; no billing implementation performed:

- Preserve the existing refundable security deposit and deposit ledger independently of rent and utilities. Paying months ahead does not replace or automatically fund a deposit. Preserve existing collection, deduction, refund and renewal history.
- Let the property manager configure optional named monthly charges for a tenancy, such as Water K100 or Electricity K150. Proposed first version: fixed amounts, with property-level defaults copied into a lease and explicit tenancy-level adjustments. Presets must not automatically add charges.
- Show each charge as a separate labelled line on the same monthly invoice as rent, with one invoice total and the existing payment flow. Example: rent K1500 + water K100 + electricity K150 = K1750 for that month. Keep base rent, utility totals and refundable deposits distinguishable in documents and reports.
- Existing InvoiceLine kinds already include utility and deposit; ordinary invoices support multiple lines. Automatic rent generation currently creates only a rent line. Recurring monthly extra charges are a new capability to build, not already enabled by those line kinds.
- The manager should choose a name, amount and effective start/end month. Changes apply prospectively to unissued periods, without changing issued/paid invoices or lease terms silently. Generation retries must not duplicate monthly charges. Stopped charges cease only for subsequent eligible periods.
- Preview exactly which months and charges an advance payment covers. A payment for two months of rent must not silently mark two months of utilities or a deposit paid. Existing advance/checklist/spreadsheet paths must use the same agreed charge policy, preserve reviewed amounts and refuse stale reviews when charges change.
- Partial payment settles only the amount actually received. Before implementation, agree how a mixed invoice's partial payment is attributed between rent and utilities for statements and deposit handling; do not claim either is fully paid merely because the other is covered.
- Metered or variable utilities remain manual one-off invoice charges initially. Meter readings, shared-bill splitting and estimating unknown future usage are outside the fixed-charge first version. The owner has not yet chosen whether variable utilities should recur as reminders awaiting an entered amount.
- This is a business-scope addition. Detailed billing/payment design and implementation retain the established payment-owner workflow; no provider, payout or collection behavior is changed by this plan.

## 7. Permissions, performance and financial boundaries

- Workspace defaults/requirement overrides use existing CanManageOrganization policy, not a new ambiguous 'admin' role. Scope-sensitive property/unit creation and editing retain current property-manager permissions. Scoped managers can read only effective configuration for their assigned properties; they cannot alter organization-wide requirements or view another property's tenants through room grouping.
- Audit policy changes, group creation and material classification changes. Collect only necessary student/third-party data and apply current masking/export/deletion controls.
- Validate fields in frontend and backend. Backend rejects cross-workspace/property references, unknown settings, invalid combinations, unsafe arrangement edits and stale concurrent changes.
- Read profiles and groups in bounded batch queries. Measure property/unit and tenant list query counts at 1 and 50 rows; no query-per-row regression. Keep filters, counts and occupancy aggregations in the database.
- Do not introduce new billing cycles as a side effect of presets. Inventory/profile phases preserve existing billing. Deliver the requested monthly extra charges as a separate billing increment, checking their effects on invoices, advances, deposits, late fees, reminders, payments and reports before release.
- Separate term/annual billing is removed from this proposal following the owner's monthly-advance preference. If enforcing an advance-payment requirement is requested, first agree its lease wording, due dates and effect on balances/reminders; recording an advance and requiring an advance are different behaviors. Preserve exact money and existing payment implementation ownership; do not modify collection/provider flows in the inventory phases.

## 8. Phased delivery and reviewable commits

| Phase | Scope and commit boundaries | Completion evidence |
|---|---|---|
| 0 | Catch TEST up to exact main through develop and a test-v tag | All four CI gates; staging deployment; source hashes, migrations, HTTPS and preservation checks |
| 1 | Unit kind and room group models/migrations; then shared validation/permissions/API; then import/assistant adapters | Existing units unchanged; grouping/arrangement/race tests; flat list query counts |
| 2 | Requirements registry and workspace/property overrides; then all document/portal/import/filter adapters | Context-specific rules and address fallback; authorization and grandfathering coverage |
| 3 | Reviewed Figma; then property/unit drawers/grouped list; then requirements forms and bounded add-beds flow | Frontend validation, Node tests, production build and desktop/mobile browser flows |
| 3B | Optional fixed monthly charges, separate lease/invoice lines, effective dates and advance-payment coverage review; preserve deposits | Shared generator/advance/import consistency; retry and concurrent change coverage; exact totals; separate deposit evidence |
| 4 | TEST feature release and manager review | Synthetic mixed portfolio walkthrough, migration/preservation checks and explicit acceptance before production |
| Later | Academic renewals; reviewed room/bed conversion; short stays | Separate approved plans and focused releases |

Commit each coherent concern separately, including meaningful tests alongside behavior. Start implementation on a clean feature branch based on the caught-up develop, preserving unrelated root work. This document authorizes no production deployment. No new inventory/profile behavior should reach main before TEST review.

## 9. Validation before feature TEST release

- Backend: manage.py check, Ruff, migration drift check and full pytest for shared behavior. Run PostgreSQL tests for locks/constraints as well as SQLite functional tests.
- Cover unauthenticated/tenant/forbidden manager access, workspace/property isolation, invalid settings and group references, duplicate names, stale/concurrent creation and arrangement refusal. Exercise imports and assistant entry points.
- Preserve monthly invoice totals and lease behavior across whole-house, flat, room, bed and commercial examples. Test that property changes do not mutate signed documents, posted invoices or historical receipts.
- Monthly extra charges: verify named lines and totals, optional defaults, lease overrides, effective months, prospective edits, no generation duplicates, partial payments, rent-only vs rent-plus-charges advances, stale review refusal and unchanged deposit collection/ledger balances. Cover current checklist/history/spreadsheet paths and make no claim that unknown metered amounts are prepaid.
- Cover no-lease and mixed-property requirements, stricter property/default changes, address fallback, unchanged individual/company rules and document-specific enforcement.
- Frontend: relevant Node tests and production build; manager and tenant flows on desktop and 390px mobile. Include errors, empty groups, archived units, existing unspecified units, blocked conversion and form state after validation failure.
- Deployed TEST: source and container image agreement, no pending migrations, runtime-policy checks, protected endpoints, new schema fields, public app/assets/health and reviewed synthetic fixtures. Preserve TEST source environment/operational switches and customer/financial data. Confirm production containers/configuration unchanged. Do not send real notices or move money for validation.

## 10. Future short stays

Reuse physical properties, units and room groups. Add a separate reservation model with date-range availability, arrival/departure and booking charges. Current open leases hold a unit regardless of arbitrary future dates, so simply adding nightly_rent or weakening the one-active-lease constraint is insufficient. Long-stay and reservation inventory must ultimately share an explicit conflict policy. Booking channels, housekeeping and seasonal rates are later scope; none belongs in this first release.

## 11. Implementation decisions

1. Initial presets: Residential, Boarding house, Student accommodation, Commercial and Custom. Boarding and student presets both allow the property's address as fallback; student adds optional institution/number fields.
2. Initial room arrangements remain fixed once used; safe whole-room/bed conversion follows later. This prevents the first release from promising reversible capacity/pricing conversion it does not yet support.
3. Unit kinds and optional student fields should remain a short controlled list initially. Additional kinds can use Other until there is a real workflow requirement.

These choices follow the owner's instruction to build the full plan for TEST. Sponsor access is explicitly excluded. Monthly advances and security deposits remain supported.

## 12. Execution checklist (10 December)

- [x] Catch TEST up with main and independently verify preservation.
- [x] Unit kinds with existing units retained as unspecified; physical room groups and database constraints.
- [x] Property-scoped room CRUD and shared unit validation, fixed arrangement, filters and efficient list reads.
- [x] Optional kind/room columns in unit and combined tenancy imports, with preview binding to exact room identity.
- [x] Handy room creation/lookup, extended unit action, idempotent creation and current scope checks on retry.
- [x] Updated Handy knowledge and reproducible TEST-only action/knowledge export; direct-read table grants unchanged.
- [ ] Complete full-suite/real PostgreSQL validation and review this backend increment before TEST deployment.
- [x] Implement property/workspace requirements, optional tenant accommodation extension and address fallback.
- [x] Prepare editable Figma and implement frontend unit/room controls, rental settings and contact forms. Browser validation is in progress.
- [x] Implement optional recurring monthly extra charges, separate invoice lines and prospective changes; preserve deposits and monthly advances. Provider/collection/payout code is unchanged.
- [x] Measure list, import and bed-batch query scaling; fix document schedule N+1 reads and split frontend screen loading. See the performance review.
- [ ] Feature TEST rollout and manager acceptance; separate production authorization afterward.

Handy action availability in the provider console is a separate activation step
after backend TEST deployment. Exported artifacts do not claim provider sync.
