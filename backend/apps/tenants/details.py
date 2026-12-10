"""Onboarding completeness, shared by manual entry, imports and documents.

These are Dwella's document requirements, not verification by an ID/tax issuer.
Incomplete records remain usable for payments, repairs and existing documents.
"""

from rest_framework.exceptions import ValidationError

from apps.organizations.rental_profiles import resolve_profile

LABELS = {
    "full_name": "Full legal name",
    "phone_number": "Phone",
    "tpin": "TPIN",
    "national_id": "Identity document number",
    "billing_address": "Billing address",
    "identity_country": "Identity issuing country",
    "company_registration": "Company registration",
    "representative_name": "Authorised representative",
    "representative_phone": "Representative phone",
}


def tpin_required(get):
    """Only companies need a TPIN. Individuals, such as students, may not have one."""
    return get("tenant_type", "individual") == "company"


def field_rules(profile):
    common = ["full_name", "phone_number"]
    if profile["billing_address_required"]:
        common.append("billing_address")
    return {
        "individual": [*common, "national_id", "identity_country"],
        "company": [
            *common[:2],
            "tpin",
            *common[2:],
            "company_registration",
            "representative_name",
            "representative_phone",
        ],
    }


def rental_profile_payload(organization=None, property=None):
    profile = resolve_profile(organization, property)
    return {**profile, "required_fields_by_type": field_rules(profile)}


def requirements_for(tenant, *, property=None, organization=None):
    from apps.leases.models import Lease

    organization = organization or (
        None if isinstance(tenant, dict) else getattr(tenant, "organization", None)
    )
    profile = resolve_profile(organization, property)
    if property is None and not isinstance(tenant, dict) and getattr(tenant, "pk", None):
        if "leases" in getattr(tenant, "_prefetched_objects_cache", {}):
            leases = [lease for lease in tenant.leases.all() if lease.status in Lease.OPEN_STATUSES]
        else:
            leases = list(
                tenant.leases.filter(status__in=Lease.OPEN_STATUSES).select_related(
                    "unit__property"
                )
            )
        profiles = [resolve_profile(organization, lease.unit.property) for lease in leases]
        if profiles:
            profile = {
                **profile,
                "billing_address_required": all(p["billing_address_required"] for p in profiles),
                "student_details_enabled": any(p["student_details_enabled"] for p in profiles),
                "sponsor_details_enabled": any(p["sponsor_details_enabled"] for p in profiles),
            }
    get = (
        tenant.get
        if isinstance(tenant, dict)
        else lambda key, default="": getattr(tenant, key, default)
    )
    rules = field_rules(profile)
    return {
        **profile,
        "required_fields": rules[get("tenant_type", "individual")],
        "required_fields_by_type": rules,
    }


def missing_details(tenant, *, property=None, organization=None):
    get = tenant.get if isinstance(tenant, dict) else lambda key: getattr(tenant, key, "")
    fields = requirements_for(tenant, property=property, organization=organization)[
        "required_fields"
    ]
    return [
        {"field": key, "label": LABELS[key]} for key in fields if not str(get(key) or "").strip()
    ]


def require_document_details(tenant, *, property=None):
    missing = missing_details(tenant, property=property)
    if missing:
        raise ValidationError(
            {
                "tenant_details": ["Complete tenant details before issuing this document."],
                "missing_fields": [item["field"] for item in missing],
            }
        )


def receipt_missing_details(payment):
    # Existing recorded receipts remain available when tenant details change.
    prop = payment.invoice.unit.property if payment.invoice.unit_id else None
    inherits = prop is None or not (
        {"preset", "billing_address_required"} & prop.rental_profile.keys()
    )
    since = [
        payment.tenant.document_requirements_since,
        getattr(payment.organization, "requirements_changed_at", None) if inherits else None,
        getattr(prop, "requirements_changed_at", None),
    ]
    if payment.created_at < max(value for value in since if value is not None):
        return []
    return missing_details(payment.tenant, property=prop, organization=payment.organization)


def document_billing_address(tenant, unit=None):
    if tenant.billing_address or unit is None:
        return tenant.billing_address
    if not resolve_profile(tenant.organization, unit.property)["billing_address_required"]:
        return f"{unit.property.address} · {unit.name}"
    return ""


def missing_details_q(organization, scope):
    from django.db.models import Exists, OuterRef, Q

    from apps.leases.models import Lease
    from apps.organizations.rental_profiles import property_requires_address_q

    workspace_required = resolve_profile(organization)["billing_address_required"]
    current = Lease.objects.filter(
        scope.q("unit__property_id"), tenant_id=OuterRef("pk"), status__in=Lease.OPEN_STATUSES
    )
    relaxed = current.exclude(property_requires_address_q("unit__property__", workspace_required))
    address_required = Q(Exists(current)) & ~Q(Exists(relaxed))
    if workspace_required:
        address_required |= ~Q(Exists(current))
    return (
        Q(full_name="")
        | Q(phone_number="")
        | (Q(billing_address="") & address_required)
        | Q(tenant_type="company", tpin="")
        | (Q(tenant_type="individual") & (Q(national_id="") | Q(identity_country="")))
        | (
            Q(tenant_type="company")
            & (Q(company_registration="") | Q(representative_name="") | Q(representative_phone=""))
        )
    )
