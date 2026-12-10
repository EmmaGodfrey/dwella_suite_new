import json

from .rendering import digest


def fingerprint(data):
    return digest(json.dumps(data, sort_keys=True, ensure_ascii=False).encode())


def branding(organization):
    """Branding frozen into each document. Absent keys keep unbranded fingerprints stable."""
    values = {}
    if organization.logo and organization.logo_sha256:
        values["logo"] = organization.logo.name
        values["logo_sha256"] = organization.logo_sha256
    for key, field in [
        ("accent", "document_accent"),
        ("footer_note", "document_footer_note"),
        ("signatory_name", "lease_signatory_name"),
        ("signatory_title", "lease_signatory_title"),
    ]:
        if getattr(organization, field):
            values[key] = getattr(organization, field)
    # Documents issued before this setting existed carry no key and keep their credit.
    if not organization.show_dwella_credit:
        values["hide_credit"] = True
    return values


def issuer(organization, *, tpin=False):
    """Who issues a document. The TPIN is for money documents only: leases leave it out,
    because it would change the frozen source of every lease already out for signing."""
    config = getattr(organization, "smart_invoice", None) if tpin else None
    return {
        **branding(organization),
        **({"tpin": config.tpin} if config and config.tpin else {}),
        "name": str(organization),
        "address": ", ".join(
            filter(None, [organization.address, organization.town, organization.country])
        ),
        "email": organization.email,
        "phone_number": organization.phone_number,
        "currency": organization.currency,
    }


def charge_schedule(lease):
    return [
        {
            "name": charge.name,
            "kind": charge.kind,
            "amount": str(charge.amount),
            "start_month": str(charge.start_month),
            "end_month": str(charge.end_month) if charge.end_month else None,
        }
        for charge in lease.monthly_charges.all()
    ]


def lease_source(lease):
    charges = charge_schedule(lease)
    return {
        **({"monthly_charges": charges} if charges else {}),
        "reference": lease.reference,
        "issuer": issuer(lease.organization),
        "tenant_name": lease.tenant.full_name,
        "tenant_email": lease.tenant.email,
        "tenant_phone": lease.tenant.phone_number,
        "premises": f"{lease.unit.property.name} · {lease.unit.name}",
        "property_address": lease.unit.property.address,
        **{
            name: str(getattr(lease, name))
            for name in [
                "start_date",
                "end_date",
                "monthly_rent",
                "deposit_amount",
                "rent_due_day",
                "late_fee_percent",
                "late_fee_grace_days",
                "notice_period_months",
            ]
        },
    }


def payment_options(organization):
    from django.conf import settings

    from apps.billing.models import PaymentInstruction

    return {
        # Tenants with a Dwella account can pay online when collections are on.
        "online_payment": settings.LENCO_PAYMENTS_ENABLED,
        "payment_instructions": [
            item.as_snapshot()
            for item in PaymentInstruction.objects.filter(organization=organization)
        ],
    }


def invoice_source(invoice):
    from apps.tenants.details import document_billing_address

    return {
        **payment_options(invoice.organization),
        "reference": invoice.reference,
        "issuer": issuer(invoice.organization, tpin=True),
        "tenant_name": invoice.tenant.full_name,
        "tenant_tpin": invoice.tenant.tpin,
        "tenant_billing_address": document_billing_address(invoice.tenant, invoice.unit),
        "tenant_email": invoice.tenant.email,
        "tenant_phone": invoice.tenant.phone_number,
        "premises": f"{invoice.unit.property.name} · {invoice.unit.name}" if invoice.unit else "—",
        "property_address": invoice.unit.property.address if invoice.unit else "",
        "lease_reference": invoice.lease.reference if invoice.lease else "",
        "issue_date": str(invoice.issue_date),
        "due_date": str(invoice.due_date),
        "period": (
            str(invoice.period_start)
            if invoice.period_start
            else "Balance brought forward"
            if invoice.is_opening_balance
            else "One-off charge"
        ),
        "status": invoice.get_status_display(),
        "total": str(invoice.total),
        "amount_paid": str(invoice.amount_paid),
        "balance": str(invoice.balance),
        "lines": [
            {
                "description": line.description,
                "kind": line.get_kind_display(),
                "amount": str(line.amount),
            }
            for line in invoice.lines.order_by("pk")
        ],
        "payments": [
            {
                "receipt": pay.receipt_number,
                "amount": str(pay.amount),
                "date": str(pay.paid_on),
                "method": pay.get_method_display(),
            }
            for pay in invoice.payments.filter(reversed_at__isnull=True).order_by("pk")
        ],
    }
