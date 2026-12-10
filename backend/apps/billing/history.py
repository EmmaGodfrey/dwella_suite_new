"""Record rent a tenant already paid, month by month, in one go.

For a landlord catching up on past months: each row is a month with its own amount, date
and method. The month must fall inside a lease the tenant had; its invoice is paid, or made
first when it was never issued. Nothing is sent to the tenant. Past-month catch-up invoices
skip fiscal submission; current and future rent retain normal fiscal handling.
The whole table goes through together
or not at all, and sending it again with the same operation id records nothing twice.
"""

import csv
from datetime import datetime
from decimal import Decimal
from io import StringIO

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.leases.models import Lease
from apps.notifications.actor_context import quiet_billing_notices
from apps.payments.models import Collection

from .models import Invoice, Payment
from .monthly_charges import load_charges, monthly_lines, monthly_signature, monthly_total
from .operations import reserve_payment_operation
from .services import (
    _operation_hash,
    add_months,
    create_invoice,
    month_bounds,
    record_payment,
)

MAX_HISTORY_ROWS = 36
MAX_MATCHING_LEASES = 144


def _matching_leases(leases, tenant, months):
    coverage = Q(pk__in=[])
    for month in months:
        first, last = month_bounds(month)
        coverage |= Q(start_date__lte=last, end_date__gte=first)
    return leases.filter(
        coverage, tenant=tenant, status__in=(Lease.Status.ACTIVE, Lease.Status.ENDED)
    )


def _effective_end(lease):
    if lease.status == Lease.Status.ENDED and lease.ended_at:
        return min(lease.end_date, timezone.localtime(lease.ended_at).date())
    return lease.end_date


def _lease_for(month, leases, invoices):
    """The lease that covers `month`: the one already billed for it, else the one running on
    its first day, else any that overlaps it. Drafts and unsigned leases never count."""
    first, last = month_bounds(month)
    covering = [
        lease
        for lease in leases
        if lease.status in (Lease.Status.ACTIVE, Lease.Status.ENDED)
        and lease.start_date <= last
        and _effective_end(lease) >= first
    ]
    if not covering:
        return None
    if len({lease.unit_id for lease in covering}) > 1:
        raise ValueError(
            "More than one lease covers this month on different units. "
            "Record against the specific invoice instead."
        )
    for lease in covering:
        if invoices.get((lease.pk, month)) or (
            lease.renewal_of_id and invoices.get((lease.renewal_of_id, month))
        ):
            return lease
    running = [lease for lease in covering if lease.start_date <= first <= lease.end_date]
    return (running or covering)[0]


def _spans(leases):
    spans = [
        f"{lease.start_date:%d %b %Y} to {lease.end_date:%d %b %Y}"
        for lease in leases
        if lease.status in (Lease.Status.ACTIVE, Lease.Status.ENDED)
    ]
    return "; ".join(spans) or "no signed or ended lease"


def plan_history(*, tenant, rows, leases, invoices, today=None):
    """What each row would do, without writing anything. One dict per row:
    `error` (a plain message) or `lease`, `invoice` (existing, or None when it will be
    made), `balance` (what is still owed on it)."""
    today = today or timezone.localdate()
    months = {row["month"] for row in rows}
    leases = list(
        _matching_leases(leases, tenant, months).select_related(
            "renewal_of", "organization", "tenant"
        )[: MAX_MATCHING_LEASES + 1]
    )
    if len(leases) > MAX_MATCHING_LEASES:
        raise ValidationError({"rows": ["Too many matching leases. Record fewer months at once."]})
    lease_ids = [lease.pk for lease in leases] + [
        lease.renewal_of_id for lease in leases if lease.renewal_of_id
    ]
    existing = {}
    for invoice in (
        invoices.filter(lease_id__in=lease_ids, period_start__in=months)
        .exclude(status=Invoice.Status.VOID)
        .exclude(is_opening_balance=True)
        .annotate(
            payment_pending=Exists(
                Collection.objects.filter(invoice_id=OuterRef("pk"), status="pending")
            )
        )
    ):
        existing.setdefault((invoice.lease_id, invoice.period_start), invoice)
    unbilled = [
        lease
        for lease in leases
        if any(
            (lease.pk, month) not in existing and (lease.renewal_of_id, month) not in existing
            for month in months
        )
    ]
    if unbilled:
        load_charges(unbilled, months)
    return plan_history_rows(rows=rows, leases=leases, existing=existing, today=today)


def plan_history_rows(*, rows, leases, existing, today):
    """Pure planner shared by single-tenant history and the batched spreadsheet."""
    seen, plan = set(), []
    for row in rows:
        month = row["month"]
        if month in seen:
            plan.append({"error": "This month is listed more than once."})
            continue
        seen.add(month)
        if month > add_months(today.replace(day=1), 1):
            plan.append({"error": "Only months up to next month can be recorded."})
            continue
        try:
            lease = _lease_for(month, leases, existing)
        except ValueError as error:
            plan.append({"error": str(error)})
            continue
        if lease is None:
            coverage = (
                f"This tenant's leases: {_spans(leases)}."
                if leases
                else "Choose a month within the tenant's signed or ended lease dates."
            )
            plan.append({"error": f"No lease covers {month:%B %Y}. {coverage}"})
            continue
        if lease.billed_from and month < lease.billed_from.replace(day=1):
            plan.append(
                {
                    "error": f"{month:%B %Y} was before billing started on this lease "
                    f"({lease.billed_from:%d %b %Y}), so it is not billed here."
                }
            )
            continue
        invoice = existing.get((lease.pk, month)) or (
            existing.get((lease.renewal_of_id, month)) if lease.renewal_of_id else None
        )
        if invoice is not None:
            if invoice.status == Invoice.Status.PAID:
                plan.append({"error": f"{month:%B %Y} is already fully paid."})
                continue
            if invoice.payment_pending:
                plan.append({"error": f"{month:%B %Y} has an online payment being confirmed."})
                continue
            balance = invoice.balance
        else:
            balance = monthly_total(lease, month)
        if row["amount"] > balance:
            plan.append(
                {
                    "error": f"Only {balance} is owed for {month:%B %Y}"
                    + ("" if invoice else " (rent and monthly charges)")
                    + "."
                }
            )
            continue
        plan.append(
            {
                "lease": lease,
                "invoice": invoice,
                "balance": balance,
                "month": month,
                "charge_signature": monthly_signature(lease, month) if invoice is None else [],
            }
        )
    return plan


def _errors(rows, plan):
    return [
        f"Row {number} ({row['month']:%b %Y}): {item['error']}"
        for number, (row, item) in enumerate(zip(rows, plan, strict=True), start=1)
        if "error" in item
    ]


@transaction.atomic
def record_tenant_history(
    *, tenant, rows, leases, invoices, operation_id, recorded_by=None, today=None, review=None
):
    """Record every row, or none. Returns (payments, replayed), in row order."""
    today = today or timezone.localdate()
    if not rows or len(rows) > MAX_HISTORY_ROWS:
        raise ValidationError({"rows": [f"Add between 1 and {MAX_HISTORY_ROWS} months."]})
    fingerprint = _operation_hash(
        tenant=tenant.pk,
        rows=[
            [
                str(r["month"]),
                str(r["amount"]),
                str(r["paid_on"]),
                r["method"],
                r["reference"],
                r["notes"],
            ]
            for r in rows
        ],
    )
    reserve_payment_operation(tenant.organization_id, operation_id)
    # Locks go lease first (in id order), then invoices, as every money operation does.
    months = {row["month"] for row in rows}
    candidates = list(
        _matching_leases(leases, tenant, months)
        .order_by("pk")
        .values_list("pk", flat=True)[: MAX_MATCHING_LEASES + 1]
    )
    if len(candidates) > MAX_MATCHING_LEASES:
        raise ValidationError({"rows": ["Too many matching leases. Record fewer months at once."]})
    list(Lease.objects.select_for_update().filter(pk__in=candidates).order_by("pk"))
    earlier = list(
        Payment.objects.filter(organization_id=tenant.organization_id, operation_id=operation_id)
        .select_related("invoice")
        .order_by("pk")
    )
    if earlier:
        if {p.tenant_id for p in earlier} != {tenant.pk} or {p.operation_hash for p in earlier} != {
            fingerprint
        }:
            raise ValidationError(
                {
                    "operation_id": [
                        "This was already recorded with different details. "
                        "Check the receipts before trying again."
                    ]
                }
            )
        return earlier, True
    list(
        invoices.filter(lease_id__in=candidates, period_start__in=months)
        .order_by("pk")
        .select_for_update(of=("self",))
    )
    plan = plan_history(tenant=tenant, rows=rows, leases=leases, invoices=invoices, today=today)
    problems = _errors(rows, plan)
    if problems:
        raise ValidationError({"rows": problems})
    extras = any(len(item["charge_signature"]) > 1 for item in plan)
    if (review is not None or extras) and review != history_review(rows, plan):
        raise ValidationError(
            {"review": ["The monthly amounts changed. Review these months again."]}
        )
    with quiet_billing_notices():
        payments = _record_plan(rows, plan, operation_id, fingerprint, recorded_by, today)
    return payments, False


def history_review(rows, plan):
    return _operation_hash(
        rows=[
            [
                str(row["month"]),
                str(row["amount"]),
                str(row["paid_on"]),
                row["method"],
                row["reference"].strip(),
                row["notes"].strip(),
            ]
            for row in rows
        ],
        plan=[
            item.get("error")
            or [
                item["lease"].pk,
                item["invoice"].pk if item["invoice"] else None,
                str(item["balance"]),
                item["charge_signature"],
            ]
            for item in plan
        ],
    )


def _record_plan(rows, plan, operation_id, fingerprint, recorded_by, today):
    payments = []
    for row, item in zip(rows, plan, strict=True):
        invoice, lease, month = item["invoice"], item["lease"], row["month"]
        if invoice is None:
            invoice = create_invoice(
                organization=lease.organization,
                tenant=lease.tenant,
                lease=lease,
                period_start=month,
                issue_date=month,
                due_date=month.replace(day=lease.rent_due_day),
                lines=monthly_lines(lease, month),
                fiscal=month >= today.replace(day=1),
            )
        payments.append(
            record_payment(
                invoice=invoice,
                amount=row["amount"],
                method=row["method"],
                paid_on=row["paid_on"],
                reference=row["reference"],
                notes=row["notes"],
                recorded_by=recorded_by,
                operation_id=operation_id,
                operation_hash=fingerprint,
            )
        )
    return payments


_HEADERS = {
    "month": "month",
    "for_month": "month",
    "rent_month": "month",
    "period": "month",
    "amount": "amount",
    "amount_paid": "amount",
    "paid": "amount",
    "paid_on": "paid_on",
    "date_paid": "paid_on",
    "payment_date": "paid_on",
    "date_received": "paid_on",
    "date": "paid_on",
    "method": "method",
    "payment_method": "method",
    "reference": "reference",
    "ref": "reference",
    "notes": "notes",
    "note": "notes",
}
_METHODS = {label.lower(): value for value, label in Payment.RECEIVED_METHODS}
_METHODS.update({value: value for value, _ in Payment.RECEIVED_METHODS})
_METHODS.update(
    {
        "momo": "mobile_money",
        "mobile": "mobile_money",
        "bank": "bank_transfer",
        "eft": "bank_transfer",
        "check": "cheque",
    }
)
_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%d %B %Y")
_MONTH_FORMATS = ("%Y-%m", "%Y-%m-%d", "%b %Y", "%B %Y", "%m/%Y")


def _first_match(text, formats):
    for pattern in formats:
        try:
            return datetime.strptime(text.strip(), pattern).date()
        except ValueError:
            continue
    return None


def _file_rows(upload):
    from apps.imports.spreadsheets import uploaded_csv

    try:
        for values in csv.reader(StringIO(uploaded_csv(upload))):
            if any(len(value) > 2000 for value in values):
                raise ValidationError({"file": ["An import cell exceeds 2,000 characters."]})
            yield values
    except csv.Error as error:
        raise ValidationError(
            {"file": ["This CSV contains an oversized or malformed field."]}
        ) from error


def read_history_file(upload, *, bulk=False):
    """Rows from a CSV or Excel file, as text the table can show and edit. Nothing is
    recorded and nothing is checked against leases here; a row that cannot be read carries
    an `error` and the table lets the person fix it."""
    reader = _file_rows(upload)
    try:
        headers = {
            **_HEADERS,
            **(
                {
                    "nrc": "nrc",
                    "national_id": "nrc",
                    "phone": "phone",
                    "phone_number": "phone",
                    "property": "property",
                    "unit": "unit",
                }
                if bulk
                else {}
            ),
        }
        header = [(headers.get(h.strip().lower().replace(" ", "_"), "")) for h in next(reader)]
    except StopIteration:
        raise ValidationError({"file": ["The file is empty."]}) from None
    mapped = [name for name in header if name]
    if len(mapped) != len(set(mapped)):
        raise ValidationError({"file": ["Use each column only once; remove duplicate headers."]})
    missing = {"month", "amount", "paid_on", "method"} - set(header)
    if bulk and not {"nrc", "phone"}.intersection(header):
        missing.add("NRC or Phone")
    if missing:
        raise ValidationError({"file": ["Add these columns: " + ", ".join(sorted(missing)) + "."]})
    rows = []
    for values in reader:
        if not any(v.strip() for v in values):
            continue
        if bulk and len(values) > len(header) and any(v.strip() for v in values[len(header) :]):
            raise ValidationError(
                {"file": ["A row has more cells than the header. Check commas and quotes."]}
            )
        limit = 100 if bulk else MAX_HISTORY_ROWS
        if len(rows) >= limit:
            raise ValidationError({"file": [f"Use at most {limit} rows at a time."]})
        cells = {
            name: values[i].strip() if i < len(values) else ""
            for i, name in enumerate(header)
            if name
        }
        problems = []
        month = _first_match(cells["month"], _MONTH_FORMATS)
        if month is None:
            problems.append("Month: use a form like 2026-01 or Jan 2026.")
        paid_on = _first_match(cells["paid_on"], _DATE_FORMATS)
        if paid_on is None:
            problems.append("Date paid: use a form like 2026-01-05 or 05/01/2026.")
        try:
            amount = Decimal(cells["amount"].replace(",", ""))
            if not amount.is_finite() or amount <= 0:
                raise ValueError
        except (ValueError, ArithmeticError):
            amount = None
            problems.append("Amount: enter a number above zero.")
        method = _METHODS.get(cells["method"].lower().replace("_", " ")) or _METHODS.get(
            cells["method"].lower()
        )
        if method is None:
            problems.append("Method: use cash, mobile money, bank transfer, card or cheque.")
        rows.append(
            {
                "month": month.strftime("%Y-%m") if month else cells["month"],
                "amount": str(amount) if amount is not None else cells["amount"],
                "paid_on": paid_on.isoformat() if paid_on else cells["paid_on"],
                "method": method or "",
                "reference": cells.get("reference", "")
                if bulk
                else cells.get("reference", "")[:80],
                "notes": cells.get("notes", ""),
                **({"error": " ".join(problems)} if problems else {}),
                **(
                    {key: cells.get(key, "") for key in ("nrc", "phone", "property", "unit")}
                    if bulk
                    else {}
                ),
            }
        )
    if not rows:
        raise ValidationError({"file": ["The file has no rows."]})
    return rows
