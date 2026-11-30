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


def test_unbranded_workspace_keeps_the_legacy_snapshot_and_no_images(setup):
    org = setup[0]
    assert set(issuer(org)) == LEGACY_ISSUER_KEYS
    text, images = pdf_info(lease_for(setup))
    assert images == []
    assert "Thank you" not in text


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
