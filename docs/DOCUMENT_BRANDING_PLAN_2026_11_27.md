# Document branding plan (27 Nov 2026)

Status: PLAN ONLY. Nothing implemented. Owner decisions are listed at the end.

## Goal

Let a workspace personalise the documents Dwella produces for it, so a lease,
invoice, receipt or statement looks like it comes from the landlord or agency,
with Dwella in a small footer.

## What exists today

- `Organization.logo` (ImageField, `organizations/logos/`) is in the model and
  exposed read/write by `OrganizationSerializer`, but no screen uploads it and no
  document uses it. The write path relies on Django's ImageField check only: no
  re-encode, metadata strip, size cap or format allow-list.
- All PDFs come from one ReportLab module, `backend/apps/documents/rendering.py`:
  `invoice_pdf`, `lease_pdf`, and (through `notifications/whatsapp/documents.py`
  `render`) receipts and statements. Colours are constants (`NAVY`, `INK`, ...);
  fonts are bundled Figtree and Montserrat.
- Every document is built from a frozen snapshot (`documents/snapshots.py`,
  `issuer()` + `*_source()`), fingerprinted, and stored as a `DocumentVersion`.
  Signed leases keep the signed PDF (`SignedLeaseOriginal`).
- The issuer block shows name, address, email and phone; invoices also show the
  issuer TPIN when set. Footers say "Issued via Dwella" / "Generated via Dwella".
- The in-app lease draft preview (`frontend/src/Components/Documents/AgreementDraft.jsx`)
  is HTML that mirrors the PDF; the saved PDF stays authoritative.

## What the landlord can personalise (proposed)

| Setting | Notes |
|---|---|
| Logo | PNG, JPEG or WebP. No SVG. Shown top-left on every document. |
| Accent colour | One colour for headings, rules and table headers. Body text stays dark ink. Rejected or darkened if contrast on white is below 4.5:1. Default Dwella navy. |
| Business name on documents | Uses existing `display_name` / `name`. |
| Contact line | Existing email, phone, address, town. |
| TPIN | Existing issuer TPIN, shown on invoices and receipts. |
| Footer note | Optional, 160 characters, e.g. bank details note or "Thank you for renting with us". Plain text. |
| Lease signatory | Name and title printed under the landlord signature line (e.g. "J. Banda, Director"). |
| "Powered by Dwella" | Always present, small, in the page footer. Whether higher plans can hide it is an owner decision. |

Out of scope for this plan: custom fonts, full layout templates, WhatsApp
template branding (Meta templates are fixed), per-owner branding for agencies
(listed as a later phase).

## Rules that must hold

1. **Issued documents never change.** Branding goes into the snapshot. A logo or
   colour change affects documents generated afterwards only. Signed leases and
   their originals are never re-rendered.
2. **Logos are immutable once used.** Store each processed logo under a content
   hash (e.g. `organizations/logos/<org>/<sha256>.png`), and put that hash in the
   snapshot. Replacing the logo adds a new file; old files used by issued
   documents are kept so a re-download renders identically.
3. **The fingerprint includes branding**, so a new document version is made only
   when something on the page would actually differ.
4. **Safe uploads.** Allow-list PNG/JPEG/WebP; max 2 MB upload; reject over
   40 megapixels (decompression-bomb guard); open with Pillow, apply EXIF
   orientation, drop all metadata, flatten to RGBA PNG, downscale to at most
   600 px wide / 200 px tall. Reuse the bounded image handling already used for
   signature uploads where possible.
5. **Who can change it:** workspace admins only (not scoped property managers,
   not tenants). Each change is written to the audit log.
6. **Fallback:** no logo means today's text header, unchanged.
7. **Budgets:** one logo read per render, cached by hash; PDF must still pass
   `validate_pdf_size` (8 MB / 50 pages). A downscaled logo adds roughly 20-80 KB.

## Phases (small, reviewable commits)

### Phase 1: settings and safe upload (backend)
- Add `document_accent` (hex, nullable), `document_footer_note`,
  `lease_signatory_name`, `lease_signatory_title` to `Organization`; migration.
- New admin-only endpoint `POST/DELETE /organizations/<id>/logo/` that runs the
  sanitiser and stores the hashed file. Make `logo` read-only in
  `OrganizationSerializer` so the unsanitised path closes.
- Accent validation with contrast check. Audit entries.
- Tests: format allow-list, SVG/HTML/polyglot rejection, huge dimensions,
  EXIF stripped, permission (manager/tenant denied), audit row.

### Phase 2: snapshot and PDF rendering
- `issuer()` adds `logo_sha256`, `accent`, `footer_note`, signatory fields.
- One shared `document_header(s)` in `rendering.py` used by invoice, receipt,
  statement and lease, plus accent-aware heading/rule/table styles.
- Footer: landlord footer note on the left, "Powered by Dwella · reference ·
  page x of y" on the right.
- Lease signature page prints signatory name/title.
- Tests: no-logo output matches current layout; wide and tall logos fit the
  header box; old snapshot (no branding keys) still renders; branding change
  creates a new version for unsigned drafts only; signed lease untouched;
  receipt/statement over WhatsApp carries the logo; PDF size within limits.

### Phase 3: Settings screen (frontend, design-first)
- Figma frames first (Settings > Business > "Documents"), per the existing
  design-first workflow and the drawers-first preference.
- Drawer with: logo upload + preview + remove, accent picker (6 safe presets +
  custom hex with live contrast warning), footer note, signatory fields.
- Live preview: an A4 invoice header and lease first page using the existing
  elevated paper preview styles.
- `AgreementDraft.jsx` and the invoice preview show the logo and accent so the
  draft matches the PDF.
- Page guide step for the new drawer; Handy knowledge doc update
  (`docs/handy-agent-knowledge/08-settings-and-account-help.md`).
- Checks: production build, Node checks, Playwright at phone/desktop widths,
  light/dark, keyboard focus.

### Phase 4: later, separately agreed
- Landlord logo in the header of tenant-facing emails (`common/email_design.py`).
- Saved default lease wording and schedules per workspace (today each lease
  takes `agreement_text` / `schedule_text`).
- Per-owner branding for agencies managing for several owners (`apps/owners`).

## Owner decisions needed before building

1. Which plans get branding? Recommendation: logo, colour and footer note on
   every plan (it makes every document an advert for the landlord and Dwella);
   hiding "Powered by Dwella" only on Portfolio, or never.
2. Accent colour: free choice with contrast guard, or presets only?
   Recommendation: presets plus custom hex with the guard.
3. Should existing unsigned lease drafts and unpaid invoices pick up new
   branding automatically on next generation? Recommendation: yes for unsigned
   drafts; issued invoices keep their original look unless reissued.
4. Agency mode: is workspace-level branding enough for beta, with per-owner
   branding later? Recommendation: yes.
5. Phase order: start Phase 1-2 now (backend, invisible until a logo exists),
   then Figma review, then Phase 3.

## Release

Normal flow: focused commits on a feature branch, full backend suites
(SQLite + PostgreSQL), frontend build and checks, deploy to TEST, check a real
invoice, receipt, statement and lease with and without a logo, then production
on explicit approval.
