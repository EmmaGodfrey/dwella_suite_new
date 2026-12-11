"""Typed rental defaults. Presets describe operation, not the rented space or billing cycle."""

from django.db.models import Q
from rest_framework.exceptions import ValidationError

PRESETS = {
    "residential": {
        "billing_address_required": True,
        "student_details_enabled": False,
        "sponsor_details_enabled": False,
    },
    "boarding": {
        "billing_address_required": False,
        "student_details_enabled": False,
        "sponsor_details_enabled": True,
    },
    "student": {
        "billing_address_required": False,
        "student_details_enabled": True,
        "sponsor_details_enabled": True,
    },
    "commercial": {
        "billing_address_required": True,
        "student_details_enabled": False,
        "sponsor_details_enabled": False,
    },
    "custom": {
        "billing_address_required": True,
        "student_details_enabled": False,
        "sponsor_details_enabled": False,
    },
}
BOOLEAN_KEYS = set(PRESETS["residential"])


def validate_property_use(property_type, profile):
    if property_type == "land" and profile["preset"] in {"student", "boarding"}:
        raise ValidationError(
            {
                "rental_profile": [
                    "Land cannot be student accommodation or a boarding house. "
                    "Choose another property type or use."
                ]
            }
        )


def validate_profile(value):
    if not isinstance(value, dict) or set(value) - (BOOLEAN_KEYS | {"preset"}):
        raise ValidationError("Choose only supported rental settings.")
    if "preset" in value and (
        not isinstance(value["preset"], str) or value["preset"] not in PRESETS
    ):
        raise ValidationError({"preset": ["Choose a supported property use."]})
    if any(type(value[key]) is not bool for key in BOOLEAN_KEYS & value.keys()):
        raise ValidationError("Rental setting switches must be true or false.")
    return value


def resolve_profile(organization=None, property=None, *, workspace=None, override=None):
    config = workspace if workspace is not None else getattr(organization, "rental_profile", {})
    preset = config.get("preset", "residential")
    values = {"preset": preset, **PRESETS[preset], **config}
    local = override if override is not None else getattr(property, "rental_profile", {})
    if local.get("preset"):
        values = {"preset": local["preset"], **PRESETS[local["preset"]]}
    return {**values, **local}


def property_requires_address_q(prefix, workspace_required):
    """Equivalent address rule for SQL tenant filtering, without per-row reads."""
    root = prefix + "rental_profile__"
    explicit = Q(**{root + "has_key": "billing_address_required"}) & Q(
        **{root + "billing_address_required": True}
    )
    absent = ~Q(**{root + "has_key": "billing_address_required"})
    preset_required = Q(**{root + "has_key": "preset"}) & Q(
        **{root + "preset__in": ["residential", "commercial", "custom"]}
    )
    inherited = ~Q(**{root + "has_key": "preset"}) if workspace_required else Q(pk__in=[])
    return explicit | (absent & (preset_required | inherited))
