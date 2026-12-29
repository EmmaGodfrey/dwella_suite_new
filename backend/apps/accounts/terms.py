"""Accepting the Dwella terms, for every route that creates an account."""

from rest_framework.exceptions import ValidationError

from .models import TermsAcceptance

# The "Last updated" date of https://dwella.properties/product-terms. Change both together.
TERMS_VERSION = "2026-12-29"


def check_terms(version):
    """Refuse anything but the current terms. The client sends the version the person was shown."""
    if not version:
        raise ValidationError({"terms_version": ["Accept the Dwella terms to create an account."]})
    if version != TERMS_VERSION:
        raise ValidationError(
            {"terms_version": ["Our terms have changed. Read the new version, then accept it."]}
        )


def record_terms(user, version):
    """Call in the transaction that creates the account, so neither exists without the other."""
    TermsAcceptance.objects.create(user=user, version=version)
