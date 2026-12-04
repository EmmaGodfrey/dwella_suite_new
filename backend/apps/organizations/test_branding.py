"""Document branding: safe logo upload, accent rules, admin-only changes."""

import io
import shutil
import tempfile

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from apps.audit.models import AuditEvent

from .branding import contrast_on_white

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media():
    root = tempfile.mkdtemp(prefix="dwella-logo-")
    with override_settings(MEDIA_ROOT=root):
        yield
    shutil.rmtree(root, ignore_errors=True)


def image_bytes(fmt="PNG", size=(900, 400), exif=False):
    buffer = io.BytesIO()
    picture = Image.new("RGB", size, "#1d417e")
    kwargs = {}
    if exif:
        data = Image.Exif()
        data[0x010E] = "secret description"
        data[0x0112] = 6  # rotate 90 degrees
        kwargs["exif"] = data
    picture.save(buffer, fmt, **kwargs)
    return buffer.getvalue()


def upload(client, org, raw, name="logo.png", content_type="image/png"):
    return client.post(
        f"/api/v1/organizations/{org.public_id}/logo/",
        {"logo": SimpleUploadedFile(name, raw, content_type)},
        format="multipart",
    )


def test_admin_logo_is_resized_hashed_and_audited(team):
    org = team["org"]
    response = upload(team["admin"], org, image_bytes())
    assert response.status_code == 200, response.content
    org.refresh_from_db()
    assert len(org.logo_sha256) == 64
    assert org.logo.name.endswith(f"{org.public_id}/{org.logo_sha256}.png")
    with Image.open(org.logo.path) as saved:
        assert saved.format == "PNG"
        assert saved.width <= 600 and saved.height <= 200
    assert AuditEvent.objects.filter(organization=org, action="organization.logo_changed").exists()


def test_metadata_is_stripped_and_orientation_applied(team):
    org = team["org"]
    assert upload(team["admin"], org, image_bytes("JPEG", (400, 200), exif=True)).status_code == 200
    org.refresh_from_db()
    with Image.open(org.logo.path) as saved:
        assert not saved.getexif()
        assert "exif" not in saved.info
        assert saved.height > saved.width  # rotated by EXIF orientation 6


CASES = {
    "svg": (
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        "l.svg",
        "image/svg+xml",
    ),
    "html": (b"<html><script>alert(1)</script></html>", "l.png", "image/png"),
    "gif": (b"GIF89a" + b"\x00" * 40, "l.gif", "image/gif"),
    "pdf": (b"%PDF-1.4 fake", "l.png", "image/png"),
    "empty": (b"", "l.png", "image/png"),
}


@pytest.mark.parametrize("case", CASES)
def test_non_images_and_svg_are_rejected(team, case):
    org = team["org"]
    raw, name, content_type = CASES[case]
    assert upload(team["admin"], org, raw, name, content_type).status_code == 400
    org.refresh_from_db()
    assert not org.logo and not org.logo_sha256


def test_payload_appended_to_a_real_png_is_dropped(team):
    org = team["org"]
    raw = image_bytes() + b"<?php echo 1; ?>"
    assert upload(team["admin"], org, raw, "l.png.php").status_code == 200
    org.refresh_from_db()
    with open(org.logo.path, "rb") as saved:
        assert b"<?php" not in saved.read()


def test_oversize_and_huge_dimension_images_are_rejected(team):
    org = team["org"]
    assert upload(team["admin"], org, b"\x89PNG" + b"0" * (2 * 1024**2 + 10)).status_code == 400
    buffer = io.BytesIO()
    Image.new("1", (8000, 6000)).save(buffer, "PNG")  # 48 megapixels, small file
    assert len(buffer.getvalue()) < 2 * 1024**2
    assert upload(team["admin"], org, buffer.getvalue()).status_code == 400


def test_replacing_keeps_old_file_and_removal_clears_logo(team):
    org = team["org"]
    upload(team["admin"], org, image_bytes(size=(500, 200)))
    org.refresh_from_db()
    first_path, first_hash = org.logo.path, org.logo_sha256
    upload(team["admin"], org, image_bytes(size=(300, 120)))
    org.refresh_from_db()
    assert org.logo_sha256 != first_hash
    assert open(first_path, "rb").read()  # old file kept for issued documents
    response = team["admin"].delete(f"/api/v1/organizations/{org.public_id}/logo/")
    assert response.status_code == 200
    org.refresh_from_db()
    assert not org.logo and org.logo_sha256 == ""
    assert AuditEvent.objects.filter(organization=org, action="organization.logo_removed").exists()


def test_only_admins_change_branding(team):
    org = team["org"]
    url = f"/api/v1/organizations/{org.public_id}/"
    for key in ("a", "b", "both", "none", "outsider"):
        client = team[key]
        assert upload(client, org, image_bytes()).status_code in (403, 404)
        denied = client.patch(url, {"document_accent": "#1d417e"}, format="json")
        assert denied.status_code in (403, 404)
    org.refresh_from_db()
    assert org.document_accent == "" and not org.logo


def test_other_workspace_cannot_be_branded(team):
    other = team["other"]
    assert upload(team["admin"], other, image_bytes()).status_code in (403, 404)
    other.refresh_from_db()
    assert not other.logo


def test_logo_cannot_be_written_through_the_plain_serializer(team):
    org = team["org"]
    response = team["admin"].patch(
        f"/api/v1/organizations/{org.public_id}/",
        {"logo": SimpleUploadedFile("x.png", image_bytes(), "image/png")},
        format="multipart",
    )
    assert response.status_code == 200
    org.refresh_from_db()
    assert not org.logo


def test_accent_footer_and_signatory_are_validated_and_audited(team):
    org = team["org"]
    url = f"/api/v1/organizations/{org.public_id}/"
    for bad in ("red", "#fff", "#ffff00", "javascript:1", "#12345g"):
        assert team["admin"].patch(url, {"document_accent": bad}, format="json").status_code == 400
    too_long = team["admin"].patch(url, {"document_footer_note": "x" * 161}, format="json")
    assert too_long.status_code == 400
    response = team["admin"].patch(
        url,
        {
            "document_accent": "#0B5D3B",
            "document_footer_note": "  Thank you for renting with us  ",
            "lease_signatory_name": "J. Banda",
            "lease_signatory_title": "Director",
        },
        format="json",
    )
    assert response.status_code == 200, response.content
    org.refresh_from_db()
    assert org.document_accent == "#0b5d3b"
    assert org.document_footer_note == "Thank you for renting with us"
    event = AuditEvent.objects.get(organization=org, action="organization.branding_changed")
    assert set(event.metadata["fields"]) == {
        "document_accent",
        "document_footer_note",
        "lease_signatory_name",
        "lease_signatory_title",
    }
    # Clearing the accent restores the default.
    assert team["admin"].patch(url, {"document_accent": ""}, format="json").status_code == 200


def test_contrast_helper():
    assert contrast_on_white("#000000") > 20
    assert contrast_on_white("#ffffff") < 1.1
    assert contrast_on_white("#1d417e") > 4.5
