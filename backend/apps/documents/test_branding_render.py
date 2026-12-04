# ruff: noqa: F811  (setup fixture is imported from .tests)
"""Branded documents: logo, accent, footer note and signatory, frozen at issue time."""

import io
import shutil
import tempfile

import pypdfium2
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from apps.notifications.whatsapp.documents import render
from apps.organizations.models import Organization

from .models import DocumentVersion
from .rendering import invoice_pdf, lease_pdf
from .snapshots import fingerprint, issuer
from .tests import isolated_mail_and_throttles, prepare, setup  # noqa: F401

pytestmark = pytest.mark.django_db(transaction=True)

LEGACY_ISSUER_KEYS = {"name", "address", "email", "phone_number", "currency"}
BRANDING = {
    "document_accent": "#0b5d3b",
    "document_footer_note": "Thank you for renting with Kafue Ridge",
    "lease_signatory_name": "J. Banda",
    "lease_signatory_title": "Director",
}


@pytest.fixture(autouse=True)
def media():
    root = tempfile.mkdtemp(prefix="dwella-brand-")
    with override_settings(MEDIA_ROOT=root):
        yield
    shutil.rmtree(root, ignore_errors=True)


def logo_file(size=(900, 300)):
    stream = io.BytesIO()
    Image.new("RGB", size, "#0b5d3b").save(stream, "PNG")
    return SimpleUploadedFile("logo.png", stream.getvalue(), "image/png")


def brand(setup, size=(900, 300), **fields):
    org, _, client, _ = setup
    url = f"/api/v1/organizations/{org.public_id}/"
    sent = client.post(url + "logo/", {"logo": logo_file(size)}, format="multipart")
    assert sent.status_code == 200
    if fields:
        assert client.patch(url, fields, format="json").status_code == 200
    org.refresh_from_db()
    return org


def pdf_info(raw):
    document = pypdfium2.PdfDocument(raw)
    first = document[0]
    images = [item for item in first.get_objects() if item.type == 3]  # image objects
    text = "\n".join(page.get_textpage().get_text_range() for page in document)
    return text, images


def lease_for(setup):
    prepare(setup)
    return bytes(DocumentVersion.objects.get().pdf)


def show_credit(setup, value=True):
    org = setup[0]
    org.show_dwella_credit = value
    org.save(update_fields=["show_dwella_credit"])


def test_unbranded_workspace_keeps_the_legacy_snapshot_and_no_images(setup):
    show_credit(setup)  # the credit is off by default; turning it on is the legacy look
    org = setup[0]
    assert set(issuer(org)) == LEGACY_ISSUER_KEYS
    text, images = pdf_info(lease_for(setup))
    assert images == []
    assert "Thank you" not in text
    assert "Generated via Dwella" in text


def test_dwella_credit_is_off_by_default_and_shown_when_switched_on(setup):
    org, _, client, _ = setup
    assert org.show_dwella_credit is False
    assert issuer(org)["hide_credit"] is True
    text, _ = pdf_info(lease_for(setup))
    assert "Generated via Dwella" not in text and "Dwella" not in text
    url = f"/api/v1/organizations/{org.public_id}/"
    assert client.patch(url, {"show_dwella_credit": True}, format="json").status_code == 200
    org.refresh_from_db()
    assert "hide_credit" not in issuer(org)
    prepare(setup)
    newest = DocumentVersion.objects.order_by("-pk").first()
    assert "hide_credit" not in newest.snapshot["issuer"]
    assert "Generated via Dwella" in pdf_info(bytes(newest.pdf))[0]
    from apps.audit.models import AuditEvent

    event = AuditEvent.objects.get(action="organization.branding_changed")
    assert "show_dwella_credit" in event.metadata["fields"]


def test_hidden_credit_removes_dwella_from_the_invoice_and_names_the_workspace(setup):
    from django.utils import timezone

    from apps.billing.models import Invoice
    from apps.billing.services import generate_rent_invoices

    from .snapshots import invoice_source

    org, _, _, lease = setup
    lease.status = "active"
    lease.save()
    generate_rent_invoices(org, timezone.localdate().replace(day=1))
    # A version number is what makes the footer read "Issued via Dwella".
    snapshot = {**invoice_source(Invoice.objects.get()), "version": 1}
    raw, _ = invoice_pdf(snapshot)
    text, _ = pdf_info(raw)
    assert "Issued via Dwella" not in text and "Snapshot v1" in text
    assert pypdfium2.PdfDocument(raw).get_metadata_dict().get("Author") == str(org)
    show_credit(setup)
    shown, _ = invoice_pdf({**invoice_source(Invoice.objects.get()), "version": 1})
    assert "Issued via Dwella" in pdf_info(shown)[0]
    assert pypdfium2.PdfDocument(shown).get_metadata_dict().get("Author") == "Dwella"


def test_branded_lease_carries_logo_note_and_signatory(setup):
    org = brand(setup, **BRANDING)
    doc = prepare(setup)
    record = DocumentVersion.objects.get(public_id=doc["id"])
    assert record.snapshot["issuer"]["logo_sha256"] == org.logo_sha256
    assert record.snapshot["issuer"]["accent"] == "#0b5d3b"
    text, images = pdf_info(bytes(record.pdf))
    assert len(images) == 1
    assert "Thank you for renting with Kafue Ridge" in text
    assert "J. Banda, Director" in text


@pytest.mark.parametrize("size", [(2400, 100), (100, 1600), (50, 50)])
def test_wide_tall_and_small_logos_fit_the_header(setup, size):
    brand(setup, size=size)
    _, images = pdf_info(lease_for(setup))
    assert len(images) == 1
    left, bottom, right, top = images[0].get_bounds()
    assert right - left <= 171 and top - bottom <= 57


def test_issued_documents_never_change_when_branding_changes(setup):
    org, _, client, _ = setup
    first = prepare(setup)
    stored = bytes(DocumentVersion.objects.get(public_id=first["id"]).pdf)
    brand(setup, **BRANDING)
    record = DocumentVersion.objects.get(public_id=first["id"])
    assert bytes(record.pdf) == stored and "accent" not in record.snapshot["issuer"]
    second = prepare(setup)
    assert second["sha256"] != first["sha256"]
    newest = DocumentVersion.objects.get(public_id=second["id"])
    assert newest.snapshot["issuer"]["accent"] == "#0b5d3b"


def test_branding_changes_the_fingerprint_only_when_set(setup):
    org = setup[0]
    before = fingerprint(issuer(org))
    assert fingerprint(issuer(org)) == before
    brand(setup, document_accent="#0b5d3b")
    assert fingerprint(issuer(org)) != before


def test_old_snapshots_without_branding_keys_still_render(setup):
    show_credit(setup)
    prepare(setup)
    snapshot = dict(DocumentVersion.objects.get().snapshot)
    assert not set(snapshot["issuer"]) - LEGACY_ISSUER_KEYS
    raw, pages = lease_pdf(snapshot)
    assert raw.startswith(b"%PDF-") and pages >= 2


def test_removed_logo_does_not_alter_a_frozen_snapshot_and_missing_file_is_safe(setup):
    org, _, client, _ = setup
    brand(setup)
    doc = prepare(setup)
    snapshot = DocumentVersion.objects.get(public_id=doc["id"]).snapshot
    client.delete(f"/api/v1/organizations/{org.public_id}/logo/")
    _, images = pdf_info(lease_pdf(snapshot)[0])
    assert len(images) == 1  # file kept, so the frozen document still renders identically
    tampered = {**snapshot, "issuer": {**snapshot["issuer"], "logo_sha256": "0" * 64}}
    _, images = pdf_info(lease_pdf(tampered)[0])
    assert images == []  # content hash mismatch: never draw an unexpected file


def test_receipts_and_statements_carry_the_logo(setup):
    org = brand(setup, **BRANDING)
    base = {
        "issuer": issuer(org) | {"currency": "ZMW"},
        "reference": "RCT-0001",
        "tenant": "Tenant 2A",
    }
    receipt = {
        **base,
        "invoice": "INV-1",
        "amount": "100.00",
        "paid_on": "2026-11-01",
        "method": "Cash",
        "payment_reference": "",
        "allocation": [{"label": "Rent", "note": "Nov", "amount": "100.00"}],
        "premises": "Court · 2A",
    }
    statement = {
        **base,
        "date_from": "2026-11-01",
        "date_to": "2026-11-30",
        "opening": "0.00",
        "closing": "0.00",
        "charges": "0.00",
        "payments": "0.00",
        "rows": [],
    }
    for kind, snapshot in [("receipt", receipt), ("statement", statement)]:
        raw, _ = render(kind, snapshot)
        text, images = pdf_info(raw)
        assert len(images) == 1, kind
        assert "Thank you for renting with Kafue Ridge" in text


def test_receipts_and_statements_show_the_workspace_details_and_tpin(setup):
    org = setup[0]
    org.address, org.town = "Plot 9", "Lusaka"
    org.email, org.phone_number = "rent@kafue.test", "+260971234567"
    org.save()
    from apps.integrations.models import SmartInvoiceSettings

    SmartInvoiceSettings.objects.create(organization=org, tpin="1002003004", device_serial="DWL-01")
    org.refresh_from_db()
    snapshot = {
        "issuer": issuer(org, tpin=True),
        "reference": "RCT-0001",
        "tenant": "Tenant 2A",
        "invoice": "INV-1",
        "amount": "100.00",
        "paid_on": "2026-11-01",
        "method": "Cash",
        "payment_reference": "",
        "allocation": [{"label": "Rent", "note": "Nov", "amount": "100.00"}],
        "premises": "Court · 2A",
    }
    text, _ = pdf_info(render("receipt", snapshot)[0])
    for expected in ("Plot 9", "rent@kafue.test", "+260971234567", "TPIN: 1002003004"):
        assert expected in text
    assert "Dwella" not in text


def test_branded_invoice_renders_within_size_limits(setup):
    from django.utils import timezone

    from apps.billing.models import Invoice
    from apps.billing.services import generate_rent_invoices

    from .snapshots import invoice_source

    org, _, _, lease = setup
    lease.status = "active"
    lease.save()
    brand(setup, **BRANDING)
    generate_rent_invoices(org, timezone.localdate().replace(day=1))
    raw, pages = invoice_pdf(invoice_source(Invoice.objects.get()))
    assert len(raw) < 1024**2 and pages == 1
    _, images = pdf_info(raw)
    assert len(images) == 1
    assert Organization.objects.get(pk=org.pk).logo_sha256


def org_url(setup):
    return f"/api/v1/organizations/{setup[0].public_id}/"


def test_workspace_default_signer_is_set_once_and_offered_pre_selected(setup):
    org, user, client, _ = setup
    saved = client.patch(org_url(setup), {"default_lease_signer": user.pk}, format="json")
    assert saved.status_code == 200
    assert Organization.objects.get(pk=org.pk).default_lease_signer_id == user.pk
    signers = client.get("/api/v1/documents/versions/signers/").json()["response_data"]
    assert [row["is_default"] for row in signers if row["id"] == user.pk] == [True]
    cleared = client.patch(org_url(setup), {"default_lease_signer": None}, format="json")
    assert cleared.status_code == 200
    after = client.get("/api/v1/documents/versions/signers/").json()["response_data"]
    assert not any(row["is_default"] for row in after)


def test_default_signer_must_be_an_active_admin_of_this_workspace(setup):
    from django.contrib.auth import get_user_model

    org, _, client, _ = setup
    outsider = get_user_model().objects.create_user("out", "out@example.com", "x")
    rejected = client.patch(org_url(setup), {"default_lease_signer": outsider.pk}, format="json")
    assert rejected.status_code == 400
    org.refresh_from_db()
    assert org.default_lease_signer_id is None


def test_lease_can_override_the_printed_signatory_without_touching_the_workspace(setup):
    org, _, client, _ = setup
    client.patch(
        org_url(setup),
        {"lease_signatory_name": "J. Banda", "lease_signatory_title": "Director"},
        format="json",
    )
    inherited = prepare(setup)
    record = DocumentVersion.objects.get(public_id=inherited["id"])
    assert record.snapshot["issuer"]["signatory_name"] == "J. Banda"
    override = prepare(setup, signatory_name="A. Mwale", signatory_title="Agent")
    newest = DocumentVersion.objects.get(public_id=override["id"])
    assert newest.snapshot["issuer"]["signatory_name"] == "A. Mwale"
    assert newest.snapshot["issuer"]["signatory_title"] == "Agent"
    text, _ = pdf_info(bytes(newest.pdf))
    assert "A. Mwale, Agent" in text and "J. Banda" not in text
    cleared = prepare(setup, signatory_name="", signatory_title="")
    blank = DocumentVersion.objects.get(public_id=cleared["id"]).snapshot["issuer"]
    assert "signatory_name" not in blank and "signatory_title" not in blank
    org.refresh_from_db()
    assert org.lease_signatory_name == "J. Banda"


MIGRATION = "apps.documents.migrations.0005_keep_credit_for_open_signing"


def test_leases_already_open_for_signing_survive_the_credit_default(setup):
    """Codex review 4 Dec: the new default must not invalidate pending signing."""
    import importlib

    from django.apps import apps

    from .services import require_current

    org = setup[0]
    show_credit(setup)  # the world before the setting existed: no hide_credit key
    prepare(setup)
    record = DocumentVersion.objects.get()
    assert "hide_credit" not in record.snapshot["issuer"]
    require_current(record)
    # Deploy: the column arrives with its default (off) ...
    org.show_dwella_credit = False
    org.save(update_fields=["show_dwella_credit"])
    with pytest.raises(Exception, match="changed"):
        require_current(DocumentVersion.objects.get())
    # ... and the data migration restores it for workspaces with a lease open for signing.
    migration = importlib.import_module(MIGRATION)
    migration.keep_credit_for_open_signing(apps, None)
    require_current(DocumentVersion.objects.get())
    assert Organization.objects.get(pk=org.pk).show_dwella_credit is True


def test_the_migration_leaves_quiet_workspaces_on_the_new_default(setup):
    import importlib

    from django.apps import apps

    org = setup[0]
    migration = importlib.import_module(MIGRATION)
    migration.keep_credit_for_open_signing(apps, None)  # no document at all
    assert Organization.objects.get(pk=org.pk).show_dwella_credit is False


def test_a_configured_tpin_does_not_change_the_lease_source(setup):
    """Codex review: the issuer TPIN must not break leases already open for signing."""
    from apps.integrations.models import SmartInvoiceSettings

    from .services import require_current

    org = setup[0]
    show_credit(setup)
    prepare(setup)
    SmartInvoiceSettings.objects.create(organization=org, tpin="1002003004", device_serial="D1")
    org.refresh_from_db()
    require_current(DocumentVersion.objects.get())
    assert "tpin" not in issuer(org)
    assert issuer(org, tpin=True)["tpin"] == "1002003004"
