"""Bounded, tenant-identified monthly rent imports; preview then atomic record."""

import re
from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, Value
from django.db.models.functions import Replace
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.notifications.actor_context import quiet_billing_notices
from apps.payments.models import Collection

from .checklist import ReviewChanged
from .history import _effective_end, _record_plan, plan_history_rows
from .models import Payment
from .monthly_charges import load_charges
from .operations import reserve_payment_operation
from .services import _operation_hash, month_bounds

MAX_ROWS = 100
MAX_LEASES = 600
MAX_INVOICES = 1200


def normalize_nrc(value):
    return re.sub(r"[\s/-]", "", value)


def canonical(rows):
    return [
        [
            str(row.get(key, ""))
            for key in (
                "nrc",
                "phone",
                "property",
                "unit",
                "month",
                "amount",
                "paid_on",
                "method",
                "reference",
                "notes",
            )
        ]
        for row in rows
    ]


def load_book(*, tenants, leases, invoices, rows):
    """Three bounded reads regardless of row count. Never search other workspaces."""
    nrcs = {row["nrc"] for row in rows if row["nrc"]}
    phones = {row["phone"] for row in rows if row["phone"]}
    expression = F("national_id")
    for char in (" ", "/", "-", "\t", "\r", "\n"):
        expression = Replace(expression, Value(char), Value(""))
    people = list(
        tenants.annotate(nrc_key=expression)
        .filter(Q(identity_type="nrc", nrc_key__in=nrcs) | Q(phone_number__in=phones))
        .order_by("pk")[: MAX_LEASES + 1]
    )
    if len(people) > MAX_LEASES:
        raise ValidationError({"rows": ["Too many matching tenants. Use fewer rows."]})
    by_nrc, by_phone = defaultdict(set), defaultdict(set)
    for tenant in people:
        if tenant.identity_type == "nrc" and tenant.nrc_key:
            by_nrc[tenant.nrc_key].add(tenant.pk)
        by_phone[tenant.phone_number].add(tenant.pk)
    matches = []
    for row in rows:
        candidates = by_nrc[row["nrc"]] if row["nrc"] else by_phone[row["phone"]]
        if row["phone"]:
            candidates = candidates & by_phone[row["phone"]]
        matches.append(next(iter(candidates)) if len(candidates) == 1 else None)
    months = {r["month"] for r in rows}
    coverage = Q(pk__in=[])
    for month in months:
        first, last = month_bounds(month)
        coverage |= Q(start_date__lte=last, end_date__gte=first)
    candidates = list(
        leases.filter(
            coverage,
            tenant_id__in=[pk for pk in matches if pk],
            status__in=("active", "ended"),
        )
        .select_related("tenant", "organization", "unit__property", "renewal_of")
        .order_by("start_date", "pk")[: MAX_LEASES + 1]
    )
    if len(candidates) > MAX_LEASES:
        raise ValidationError({"rows": ["Too many matching leases. Use fewer rows."]})
    load_charges(candidates, months)
    lease_ids = {lease.pk for lease in candidates} | {
        lease.renewal_of_id for lease in candidates if lease.renewal_of_id
    }
    existing = list(
        invoices.filter(lease_id__in=lease_ids, period_start__in=months)
        .exclude(status="void")
        .exclude(is_opening_balance=True)
        .annotate(
            payment_pending=Exists(
                Collection.objects.filter(
                    invoice_id=OuterRef("pk"),
                    status="pending",
                )
            )
        )
        .order_by("pk")[: MAX_INVOICES + 1]
    )
    if len(existing) > MAX_INVOICES:
        raise ValidationError({"rows": ["Too many matching invoices. Use fewer rows."]})
    book = {}
    for invoice in existing:
        key = (invoice.lease_id, invoice.period_start)
        if key in book:
            raise ValidationError(
                {
                    "rows": [
                        "More than one rent invoice covers a month. Resolve it on Invoices first."
                    ]
                }
            )
        book[key] = invoice
    return people, matches, candidates, book, lease_ids


def plan(rows, book, today=None):
    today = today or timezone.localdate()
    people, matches, leases, existing, _ = book
    people = {tenant.pk: tenant for tenant in people}
    by_tenant = defaultdict(list)
    for lease in leases:
        by_tenant[lease.tenant_id].append(lease)
    plans, seen = [], {}
    for index, (row, tenant_id) in enumerate(zip(rows, matches, strict=True)):
        if tenant_id is None:
            plans.append(
                {
                    "error": "No unique tenant matches within your properties. "
                    "Check NRC or phone; add phone if NRC is shared."
                }
            )
            continue
        candidates = [
            lease
            for lease in by_tenant[tenant_id]
            if (
                (
                    not row["property"]
                    or lease.unit.property.name.casefold() == row["property"].casefold()
                )
                and (not row["unit"] or lease.unit.name.casefold() == row["unit"].casefold())
            )
        ]
        first, last = month_bounds(row["month"])
        covering = [
            lease
            for lease in candidates
            if lease.start_date <= last and _effective_end(lease) >= first
        ]
        # A renewal chain may share a month. Unrelated leases must never be guessed,
        # even when the tenant rents the same named unit again.
        ids = {lease.pk for lease in covering}
        roots = [lease for lease in covering if lease.renewal_of_id not in ids]
        if len(covering) > 1 and len(roots) > 1:
            plans.append(
                {
                    "error": "More than one tenancy covers this month. "
                    "Fill in Property and Unit; if it remains ambiguous, use the specific invoice."
                }
            )
            continue
        item = plan_history_rows(rows=[row], leases=candidates, existing=existing, today=today)[0]
        if "error" in item and "different units" in item["error"]:
            item = {
                "error": "More than one unit covers this month. "
                "Fill in Property and Unit to choose the tenancy."
            }
        if "error" not in item:
            lease = item["lease"]
            key = (tenant_id, lease.unit_id, row["month"])
            if key in seen:
                message = (
                    f"Rows {seen[key] + 1} and {index + 1} cover the same tenant, unit and month. "
                    "Combine them into one row."
                )
                plans[seen[key]] = {"error": message}
                item = {"error": message}
            else:
                seen[key] = index
                item["tenant_name"] = people[tenant_id].full_name
        plans.append(item)
    return plans


def review_hash(rows, plans):
    return _operation_hash(
        kind="bulk-history-review",
        rows=canonical(rows),
        plan=[
            [
                item["lease"].pk,
                item["lease"].monthly_rent,
                item.get("charge_signature", []),
                item["invoice"].pk if item["invoice"] else None,
                item["balance"],
                item["lease"].tenant_id,
                item["lease"].unit_id,
                item["lease"].rent_due_day,
                item["lease"].unit.name,
                item["lease"].unit.property.name,
                item["tenant_name"],
            ]
            if "error" not in item
            else [item["error"]]
            for item in plans
        ],
    )


def describe(rows, plans):
    ok = all("error" not in item for item in plans)
    return {
        "ok": ok,
        "review": review_hash(rows, plans) if ok else None,
        "total": sum((row["amount"] for row in rows), Decimal("0")),
        "new_invoices": sum("error" not in item and item["invoice"] is None for item in plans),
        "rows": [
            {"error": item["error"]}
            if "error" in item
            else {
                "ok": True,
                "tenant": item["tenant_name"],
                "property": item["lease"].unit.property.name,
                "unit": item["lease"].unit.name,
                "lease": item["lease"].reference,
                "invoice": item["invoice"].reference if item["invoice"] else None,
                "balance_after": item["balance"] - row["amount"],
            }
            for row, item in zip(rows, plans, strict=True)
        ],
    }


@transaction.atomic
def record(*, organization, tenants, leases, invoices, rows, review, operation_id, recorded_by):
    fingerprint = _operation_hash(kind="bulk-history", rows=canonical(rows), review=review)
    reserve_payment_operation(organization.pk, operation_id)
    earlier = list(
        Payment.objects.filter(organization=organization, operation_id=operation_id).order_by("pk")
    )
    if earlier:
        if {p.operation_hash for p in earlier} != {fingerprint}:
            raise ValidationError(
                {
                    "operation_id": [
                        "This operation was already recorded with different details. "
                        "Check Receipts."
                    ]
                }
            )
        visible = set(
            invoices.filter(pk__in=[p.invoice_id for p in earlier]).values_list("pk", flat=True)
        )
        if {p.invoice_id for p in earlier} - visible:
            raise PermissionDenied("Part of this earlier batch is outside your properties.")
        return earlier, True
    first = load_book(tenants=tenants, leases=leases, invoices=invoices, rows=rows)
    # Lease -> invoice -> organization, matching the checklist and history writers.
    from apps.leases.models import Lease

    lease_ids = first[4]
    list(
        Lease.objects.filter(pk__in=lease_ids)
        .select_for_update(of=("self",))
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    list(
        invoices.filter(lease_id__in=lease_ids, period_start__in={r["month"] for r in rows})
        .select_for_update(of=("self",))
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    fresh = load_book(tenants=tenants, leases=leases, invoices=invoices, rows=rows)
    if fresh[4] - lease_ids:
        raise ReviewChanged()
    plans = plan(rows, fresh)
    if any("error" in item for item in plans) or review_hash(rows, plans) != review:
        raise ReviewChanged()
    with quiet_billing_notices():
        payments = _record_plan(
            rows, plans, operation_id, fingerprint, recorded_by, timezone.localdate()
        )
    return payments, False
