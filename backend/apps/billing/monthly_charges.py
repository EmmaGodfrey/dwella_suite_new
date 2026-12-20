"""Fixed monthly additions share one planner across automatic billing and advance recording."""

from decimal import Decimal

from django.db.models import Max, Prefetch, Q
from django.db.models.query import prefetch_related_objects
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import Invoice, MonthlyCharge

MAX_CHARGES = 20


def validate_defaults(value):
    """Property defaults are copied into a new lease, never live-linked to it."""
    from rest_framework import serializers

    class Entry(serializers.Serializer):
        name = serializers.CharField(max_length=120)
        kind = serializers.ChoiceField(choices=["utility", "other"], default="utility")
        amount = serializers.DecimalField(
            max_digits=12, decimal_places=2, min_value=Decimal("0.01")
        )

    if not isinstance(value, list) or len(value) > MAX_CHARGES:
        raise ValidationError(f"Use at most {MAX_CHARGES} monthly charges.")
    allowed = {"name", "kind", "amount"}
    if any(not isinstance(row, dict) or set(row) - allowed for row in value):
        raise ValidationError("Use a name, type and amount for each charge.")
    serializer = Entry(data=value, many=True)
    serializer.is_valid(raise_exception=True)
    rows = serializer.validated_data
    if len({row["name"].casefold() for row in rows}) != len(rows):
        raise ValidationError("Use a different name for each monthly charge.")
    return [{**row, "amount": str(row["amount"])} for row in rows]


def live_lines(charge):
    """Lines a tenant still owes or has paid. A voided invoice does not fix a charge in place."""
    return charge.invoice_lines.exclude(invoice__status=Invoice.Status.VOID)


def initial_start_month(lease):
    """Extras on a tenancy that is already running begin now, so past months gain no new debt."""
    this_month = timezone.localdate().replace(day=1)
    return max(lease.start_date.replace(day=1), min(this_month, lease.end_date.replace(day=1)))


def initial_charge_objects(lease, defaults, start_month=None):
    rows = validate_defaults(defaults)
    if not rows:
        return []
    start_month = start_month or initial_start_month(lease)
    if Decimal(str(lease.monthly_rent)) + sum(
        (Decimal(row["amount"]) for row in rows), Decimal("0")
    ) > Decimal("9999999999.99"):
        raise ValidationError({"monthly_charges": ["The combined monthly amount is too large."]})
    return [
        MonthlyCharge(
            organization=lease.organization,
            lease=lease,
            start_month=start_month,
            **row,
        )
        for row in rows
    ]


def load_charges(leases, months):
    coverage = Q(pk__in=[])
    for month in set(months):
        coverage |= Q(start_month__lte=month) & (
            Q(end_month__isnull=True) | Q(end_month__gte=month)
        )
    prefetch_related_objects(
        leases,
        Prefetch(
            "monthly_charges",
            queryset=MonthlyCharge.objects.filter(coverage),
            to_attr="_monthly_charge_rows",
        ),
    )


def monthly_lines(lease, month):
    lines = [
        {
            "kind": "rent",
            "description": f"Rent · {month:%B %Y}",
            "amount": Decimal(str(lease.monthly_rent)),
        }
    ]
    charges = getattr(lease, "_monthly_charge_rows", None)
    if charges is None:
        charges = lease.monthly_charges.filter(start_month__lte=month).filter(
            Q(end_month__isnull=True) | Q(end_month__gte=month)
        )
    for charge in charges:
        if charge.start_month <= month and (charge.end_month is None or charge.end_month >= month):
            lines.append(
                {
                    "kind": charge.kind,
                    "description": charge.name,
                    "amount": charge.amount,
                    "monthly_charge": charge,
                }
            )
    if sum(line["amount"] for line in lines) > Decimal("9999999999.99"):
        raise ValidationError({"monthly_charges": ["The combined monthly amount is too large."]})
    return lines


def monthly_total(lease, month):
    return sum((line["amount"] for line in monthly_lines(lease, month)), Decimal("0"))


def monthly_signature(lease, month):
    return [
        [
            line["kind"],
            line["description"],
            str(line["amount"]),
            line.get("monthly_charge").pk if line.get("monthly_charge") else None,
        ]
        for line in monthly_lines(lease, month)
    ]


def require_editable_schedule(lease):
    from apps.documents.models import DocumentVersion

    if lease.status not in ("draft", "active"):
        raise ValidationError({"lease": ["Charges can change only on draft or active leases."]})
    if DocumentVersion.objects.filter(lease=lease, status__in=["ready", "signing"]).exists():
        raise ValidationError(
            {"lease": ["Finish or withdraw the signing document before changing charges."]}
        )


def validate_schedule(lease, values, instance):
    """Check each effective boundary; amounts are exact and history is bounded by this lease."""
    rows = list(
        MonthlyCharge.objects.filter(lease=lease)
        .exclude(pk=instance.pk if instance else None)
        .values("start_month", "end_month", "amount")
    )
    rows.append(values)
    start, end = values["start_month"], values.get("end_month")
    boundaries = {start} | {
        r["start_month"]
        for r in rows
        if r["start_month"] >= start and (end is None or r["start_month"] <= end)
    }
    for month in boundaries:
        active = [
            r
            for r in rows
            if r["start_month"] <= month and (r.get("end_month") is None or r["end_month"] >= month)
        ]
        if len(active) > MAX_CHARGES:
            raise ValidationError({"lease": [f"Use at most {MAX_CHARGES} active monthly charges."]})
        if Decimal(str(lease.monthly_rent)) + sum(
            (r["amount"] for r in active), Decimal(0)
        ) > Decimal("9999999999.99"):
            raise ValidationError({"amount": ["The combined monthly amount is too large."]})


def save_charge(lease, data, instance=None):
    """Called with the lease locked; keep issued lines and prior effective periods intact."""
    require_editable_schedule(lease)
    latest = (
        Invoice.objects.filter(lease=lease, period_start__isnull=False)
        .exclude(status=Invoice.Status.VOID)
        .aggregate(last=Max("period_start"))["last"]
    )
    values = (
        {
            name: getattr(instance, name)
            for name in ("name", "kind", "amount", "start_month", "end_month")
        }
        if instance
        else {}
    )
    values.update(data)
    start, end = values["start_month"], values.get("end_month")
    if start.day != 1 or (end and end.day != 1):
        raise ValidationError({"start_month": ["Choose the first day of the month."]})
    if end and end < start:
        raise ValidationError({"end_month": ["The end month must follow the start month."]})
    if values["amount"] <= 0:
        raise ValidationError({"amount": ["Enter an amount above zero."]})
    if values["kind"] not in ("utility", "other"):
        raise ValidationError({"kind": ["Only utilities or other monthly charges are supported."]})
    if start < lease.start_date.replace(day=1) or start > lease.end_date:
        raise ValidationError({"start_month": ["Choose a month within the lease dates."]})
    if end and end > lease.end_date:
        raise ValidationError({"end_month": ["Choose a month within the lease dates."]})
    material = bool(
        instance
        and any(
            values[key] != getattr(instance, key)
            for key in ("name", "kind", "amount", "start_month")
        )
    )
    used = instance is not None and live_lines(instance).exists()
    # Nothing live was billed, so its own months can be corrected; invoiced ones stay guarded below.
    correcting = instance is not None and not used and start >= instance.start_month
    if (
        (instance is None or material)
        and not correcting
        and lease.status == "active"
        and start < timezone.localdate().replace(day=1)
    ):
        raise ValidationError({"start_month": ["New changes apply to this month or later."]})
    if used and material and start <= instance.start_month:
        raise ValidationError(
            {"start_month": ["Choose a later start month for the replacement charge."]}
        )
    if latest and (instance is None or material) and start <= latest:
        raise ValidationError(
            {
                "start_month": [
                    f"Invoices already exist through {latest:%B %Y}. Choose a later month."
                ]
            }
        )
    if instance and latest and end and end < min(latest, instance.end_month or latest):
        raise ValidationError({"end_month": ["Do not change months already invoiced."]})
    others = MonthlyCharge.objects.filter(lease=lease, name__iexact=values["name"])
    if instance:
        others = others.exclude(pk=instance.pk)
    overlap = Q(end_month__isnull=True) | Q(end_month__gte=start)
    if end:
        overlap &= Q(start_month__lte=end)
    if others.filter(overlap).exists():
        raise ValidationError({"name": ["This named charge already covers one of these months."]})
    validate_schedule(lease, values, instance)
    if used and material:
        from .services import add_months

        # A future change becomes a new version. The issued row is preserved.
        closes = add_months(start, -1)
        instance.end_month = min(instance.end_month or closes, closes)
        instance.save(update_fields=["end_month", "updated_at"])
        return MonthlyCharge.objects.create(organization=lease.organization, lease=lease, **values)
    if instance:
        for key, value in values.items():
            setattr(instance, key, value)
        instance.save()
        return instance
    return MonthlyCharge.objects.create(organization=lease.organization, lease=lease, **values)
