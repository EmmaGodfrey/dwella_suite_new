"""Document branding: accent colour rules and the sanitised, hash-named logo."""

import hashlib
import re

from django.core.files.base import ContentFile
from rest_framework.exceptions import ValidationError

from apps.audit.services import record_event
from apps.documents.files import MAX_LOGO_BYTES, clean_logo, read_upload

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
MIN_CONTRAST = 4.5


def contrast_on_white(colour):
    def channel(value):
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
    luminance = 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)
    return 1.05 / (luminance + 0.05)


def validate_accent(value):
    value = (value or "").strip().lower()
    if not value:
        return ""
    if not HEX.match(value):
        raise ValidationError("Use a colour such as #1d417e.")
    if contrast_on_white(value) < MIN_CONTRAST:
        raise ValidationError("This colour is too light to read on white. Choose a darker one.")
    return value


def receipt_issuer(organization, cache=None):
    """Who a receipt or invoice is from, as shown in the app (logo, contact, TPIN, footer).

    Pass a per-request `cache` dict when serialising lists so the workspace's TPIN is
    read once, not once per row.
    """
    if cache is not None and organization.pk in cache:
        return cache[organization.pk]
    config = getattr(organization, "smart_invoice", None)
    result = {
        "name": str(organization),
        "address": organization.address,
        "town": organization.town,
        "country": organization.country,
        "phone_number": organization.phone_number,
        "email": organization.email,
        "currency": organization.currency,
        "tpin": config.tpin if config else None,
        "logo": organization.logo.url if organization.logo and organization.logo_sha256 else None,
        "accent": organization.document_accent,
        "footer_note": organization.document_footer_note,
        "show_dwella_credit": organization.show_dwella_credit,
    }
    if cache is not None:
        cache[organization.pk] = result
    return result


def set_logo(request, organization, upload):
    png = clean_logo(read_upload(upload, MAX_LOGO_BYTES))
    digest = hashlib.sha256(png).hexdigest()
    previous = organization.logo_sha256
    # Content-named and never overwritten: issued documents keep rendering the same.
    organization.logo.save(f"{organization.public_id}/{digest}.png", ContentFile(png), save=False)
    organization.logo_sha256 = digest
    organization.save(update_fields=["logo", "logo_sha256", "updated_at"])
    record_event(
        request, "organization.logo_changed", organization, organization,
        sha256=digest, previous=previous,
    )


def remove_logo(request, organization):
    previous = organization.logo_sha256
    # The file stays in storage: earlier documents still refer to it by hash.
    organization.logo = None
    organization.logo_sha256 = ""
    organization.save(update_fields=["logo", "logo_sha256", "updated_at"])
    record_event(
        request, "organization.logo_removed", organization, organization, previous=previous
    )
