import calendar
import hashlib
import json
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Max, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.common.references import next_reference
from apps.integrations import smart_invoice
from apps.leases.models import Lease

from .models import Invoice, InvoiceLine, Payment
from .monthly_charges import load_charges, monthly_lines

CENT = Decimal("0.01")


@transaction.atomic
def reverse_payment(payment, *, reason, user):
    """Correct the ledger, keeping the original receipt and who corrected it."""
    from . import deposits

    from_deposit = payment.method == Payment.Method.DEPOSIT
    if from_deposit:
        # Deposit changes lock the lease before the invoice; keep that order.
        deposits.lock(payment.invoice.lease)
    invoice = Invoice.objects.select_for_update().get(pk=payment.invoice_id)
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if hasattr(payment, "collection"):
        raise ValidationError(
            {
                "reason": [
                    "Online payments require provider reconciliation; "
                    "they cannot be reversed as cash."
                ]
            }
        )
    if payment.reversed_at:
        raise ValidationError({"reason": ["This payment has already been reversed."]})
    if not reason.strip():
        raise ValidationError({"reason": ["Explain why this payment is being reversed."]})
    payment.reversed_at = timezone.now()
    payment.reversal_reason = reason.strip()
    payment.reversed_by = user
    payment.save(update_fields=["reversed_at", "reversal_reason", "reversed_by", "updated_at"])
    refresh_totals(invoice)
    if from_deposit:
        deposits.return_reversed_payment(payment, user=user)
    return payment


def month_bounds(period_start):
    last_day = calendar.monthrange(period_start.year, period_start.month)[1]
    return period_start, period_start.replace(day=last_day)


def refresh_totals(invoice):
    """Recompute stored total/paid/status from lines and payments."""
    lines = invoice.lines.aggregate(
        total=Sum("amount"), deposit=Sum("amount", filter=Q(kind=InvoiceLine.Kind.DEPOSIT))
    )
    invoice.total = lines["total"] or Decimal("0")
    invoice.amount_paid = invoice.payments.filter(reversed_at__isnull=True).aggregate(
        total=Sum("amount")
    )["total"] or Decimal("0")
    if invoice.status != Invoice.Status.VOID:
        if invoice.amount_paid <= 0:
            invoice.status = Invoice.Status.OPEN
        elif invoice.amount_paid < invoice.total:
            invoice.status = Invoice.Status.PARTIALLY_PAID
        else:
            invoice.status = Invoice.Status.PAID
    invoice.save(update_fields=["total", "amount_paid", "status", "updated_at"])
    if lines["deposit"]:
        # Deposit money is held for the tenant: mirror it in the deposit ledger.
        from . import deposits

        deposits.sync_invoice(invoice, lines["deposit"])
    return invoice


@transaction.atomic
def create_invoice(
    *,
    organization,
    tenant,
    lines,
    issue_date,
    due_date,
    lease=None,
    unit=None,
    period_start=None,
    charged_for=None,
    notes="",
    is_opening_balance=False,
    fiscal=True,
):
    invoice = Invoice.objects.create(
        organization=organization,
        reference=next_reference(organization, Invoice, "INV"),
        tenant=tenant,
        lease=lease,
        unit=unit or (lease.unit if lease else None),
        period_start=period_start,
        issue_date=issue_date,
        due_date=due_date,
        charged_for=charged_for,
        notes=notes,
        is_opening_balance=is_opening_balance,
    )
    InvoiceLine.objects.bulk_create(InvoiceLine(invoice=invoice, **line) for line in lines)
    refresh_totals(invoice)
    # Old debt is not a new sale.
    # A month recorded after the fact was sold, and declared, before Dwella: `fiscal=False`.
    if not is_opening_balance and fiscal:
        smart_invoice.queue_sale_receipt(invoice)
    return invoice


def generate_rent_invoices(
    organization, period_start, today=None, lead_days=None, scope=None, touched=None
):
    """Issue monthly rent and fixed extras in batches of 50 locked leases.

    Charge changes use the same lease lock. Provider work registered by invoice
    creation runs on commit, after each short batch releases its locks.
    """
    today = today or timezone.localdate()
    first, last = month_bounds(period_start.replace(day=1))
    leases = (
        Lease.objects.for_organization(organization)
        .filter(status=Lease.Status.ACTIVE, start_date__lte=last, end_date__gte=first)
        .filter(Q(billed_from__isnull=True) | Q(billed_from__lte=first))
    )
    if scope is not None:
        leases = scope.filter(leases)
    upper = leases.aggregate(last=Max("pk"))["last"] or 0
    cursor = 0
    created, skipped = 0, 0
    while cursor < upper:
        with transaction.atomic():
            rows = list(
                leases.filter(pk__gt=cursor, pk__lte=upper)
                .order_by("pk")
                .select_for_update(of=("self",))
                .select_related("organization", "tenant", "unit")[:50]
            )
            if not rows:
                break
            cursor = rows[-1].pk
            load_charges(rows, [first])
            billed = set(
                Invoice.objects.filter(
                    lease_id__in={lease.pk for lease in rows}
                    | {lease.renewal_of_id for lease in rows if lease.renewal_of_id},
                    period_start=first,
                )
                .exclude(status=Invoice.Status.VOID)
                .values_list("lease_id", flat=True)
            )
            for lease in rows:
                if lease.pk in billed:
                    skipped += 1
                    continue
                if lease.renewal_of_id in billed:
                    continue
                if lead_days is not None and today < first.replace(
                    day=lease.rent_due_day
                ) - timedelta(days=lead_days):
                    continue
                create_invoice(
                    organization=organization,
                    tenant=lease.tenant,
                    lease=lease,
                    period_start=first,
                    issue_date=today,
                    due_date=max(first.replace(day=lease.rent_due_day), today),
                    lines=monthly_lines(lease, first),
                )
                created += 1
                if touched is not None:
                    touched.add(lease.unit.property_id)
    return created, skipped


@transaction.atomic
def record_payment(
    *,
    invoice,
    amount,
    method,
    paid_on,
    reference="",
    notes="",
    recorded_by=None,
    operation_id=None,
    operation_hash="",
    from_provider=False,
):
    """Record money against one invoice. `from_provider` is only for the verified
    online provider posting its own collection; everyone else waits for it."""
    # Lock the invoice so two people recording at once cannot overpay it.
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status == Invoice.Status.VOID:
        raise ValidationError({"invoice": ["This invoice is void."]})
    if not from_provider:
        from apps.payments.models import Collection

        # That money may already cover it; a hand-recorded payment would leave the
        # provider's payment with nothing to settle.
        if Collection.objects.filter(invoice=invoice, status=Collection.Status.PENDING).exists():
            raise ValidationError(
                {"invoice": ["An online payment for this invoice is still being confirmed."]}
            )
    if amount <= 0:
        raise ValidationError({"amount": ["Amount must be more than zero."]})
    if amount > invoice.balance:
        raise ValidationError(
            {"amount": [f"Only {invoice.balance} is still owed on this invoice."]}
        )
    payment = Payment.objects.create(
        organization=invoice.organization,
        receipt_number=next_reference(invoice.organization, Payment, "RCT", field="receipt_number"),
        invoice=invoice,
        tenant=invoice.tenant,
        amount=amount,
        method=method,
        paid_on=paid_on,
        reference=reference,
        notes=notes,
        recorded_by=recorded_by,
        operation_id=operation_id,
        operation_hash=operation_hash,
    )
    refresh_totals(invoice)
    return payment


def open_invoices(invoices):
    """A tenant's invoices that can take a payment, oldest first.

    Void and settled invoices are left out, and so is one with an online payment
    still being confirmed: that money may already cover it.
    """
    return (
        invoices.filter(status__in=Invoice.UNPAID_STATUSES)
        .exclude(collection__status="pending")
        .order_by(Coalesce("period_start", "due_date"), "due_date", "pk")
    )


MAX_ADVANCE_MONTHS = 12


def add_months(first, months):
    index = first.year * 12 + first.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def advance_schedule(lease, extra, today):
    """Bill the lease's coming months so `extra` money has invoices to land on.

    Starts after the last month already billed, never goes past the lease end or
    `MAX_ADVANCE_MONTHS`, and makes only as many invoices as the money needs.
    Returns them, or raises when the lease cannot absorb it all.
    """
    if lease.status != Lease.Status.ACTIVE:
        raise ValidationError({"amount": ["Only an active lease can be billed ahead."]})
    this_month = today.replace(day=1)
    # A renewal continues the lease it follows: a month that one already billed (it
    # ended mid-month) is never billed again, as in generate_rent_invoices.
    billed_by = [lease.pk, *([lease.renewal_of_id] if lease.renewal_of_id else [])]
    latest = (
        Invoice.objects.filter(lease_id__in=billed_by, period_start__isnull=False)
        .exclude(status=Invoice.Status.VOID)
        .aggregate(last=Max("period_start"))["last"]
    )
    month = add_months(latest, 1) if latest else this_month
    month = max(month, lease.start_date.replace(day=1))
    if lease.billed_from and month < lease.billed_from:
        month = lease.billed_from.replace(day=1)
    created = []
    load_charges([lease], [add_months(month, n) for n in range(MAX_ADVANCE_MONTHS)])
    while extra > 0:
        if month > lease.end_date or len(created) >= MAX_ADVANCE_MONTHS:
            ends = ""
            if month > lease.end_date:
                ends = f"The lease ends on {lease.end_date:%d %B %Y}. "
            raise ValidationError(
                {
                    "amount": [
                        f"{ends}{extra} is left over after the months this lease can still be "
                        "billed. Record a smaller amount."
                    ]
                }
            )
        lines = monthly_lines(lease, month)
        total = sum((line["amount"] for line in lines), Decimal(0))
        applied = min(extra, total)
        created.append(
            {
                "month": month,
                "lines": lines,
                "total": total,
                "applied": applied,
                "balance_after": total - applied,
            }
        )
        extra -= applied
        month = add_months(month, 1)
    return created


def advance_review(lease, schedule):
    return _operation_hash(
        lease=lease.pk,
        rows=[
            [
                str(row["month"]),
                str(row["applied"]),
                [
                    [
                        line["kind"],
                        line["description"],
                        str(line["amount"]),
                        line["monthly_charge"].pk if line.get("monthly_charge") else None,
                    ]
                    for line in row["lines"]
                ],
            ]
            for row in schedule
        ],
    )


def advance_invoices(lease, extra, today, review=None):
    lease = Lease.objects.select_for_update().get(pk=lease.pk)
    schedule = advance_schedule(lease, extra, today)
    if (
        review is not None or any(len(row["lines"]) > 1 for row in schedule)
    ) and review != advance_review(lease, schedule):
        raise ValidationError(
            {"advance_review": ["The monthly amounts changed. Review the advance again."]}
        )
    return [
        create_invoice(
            organization=lease.organization,
            tenant=lease.tenant,
            lease=lease,
            period_start=row["month"],
            issue_date=today,
            due_date=max(row["month"].replace(day=lease.rent_due_day), today),
            lines=row["lines"],
        )
        for row in schedule
    ]


def payment_plan(invoices, amount):
    """Where `amount` would go, without recording anything: the same order the
    payment itself uses, over every open invoice (not a page of them)."""
    rows, owed, remaining = [], Decimal("0"), amount
    for invoice in open_invoices(invoices):
        owed += invoice.balance
        part = min(remaining, invoice.balance)
        if part > 0:
            rows.append((invoice, part))
            remaining -= part
    held = (
        invoices.filter(status__in=Invoice.UNPAID_STATUSES, collection__status="pending")
        .distinct()
        .count()
    )
    return {"rows": rows, "owed": owed, "surplus": max(remaining, Decimal("0")), "held": held}


def _operation_hash(**request):
    """A fingerprint of everything the person asked for in one request."""
    return hashlib.sha256(json.dumps(request, sort_keys=True, default=str).encode()).hexdigest()


def _earlier_attempt(tenant, operation_id, fingerprint):
    """Payments an earlier request with this operation id already recorded, if any."""
    earlier = list(
        Payment.objects.filter(organization_id=tenant.organization_id, operation_id=operation_id)
        .select_related("invoice")
        .order_by(Coalesce("invoice__period_start", "invoice__due_date"), "invoice__due_date", "pk")
    )
    if not earlier:
        return None
    if {p.tenant_id for p in earlier} != {tenant.pk} or {p.operation_hash for p in earlier} != {
        fingerprint
    }:
        raise ValidationError(
            {
                "operation_id": [
                    "This payment was already recorded with different details. "
                    "Check the receipts before trying again."
                ]
            }
        )
    return earlier


@transaction.atomic
def record_tenant_payment(
    *,
    tenant,
    invoices,
    amount,
    method,
    paid_on,
    operation_id,
    reference="",
    notes="",
    recorded_by=None,
    advance=False,
    leases=None,
    selection=None,
    advance_review=None,
):
    """Spread one payment over a tenant's open invoices, oldest first.

    `invoices` is the tenant's invoice queryset (already limited to what the person
    may work on). One Payment, and so one receipt, is made per invoice it reaches,
    each through `record_payment`. Money beyond every open invoice is refused and
    nothing is recorded, unless `advance` is set: then the tenant's lease (from
    `leases`, the ones the person may work on) is billed for its coming months and
    the rest lands on those invoices. There is no stored credit.

    `operation_id` names this attempt: sending it again returns the payments it
    already made instead of paying twice. Returns (payments, replayed), oldest
    invoice first.
    """
    if amount <= 0:
        raise ValidationError({"amount": ["Amount must be more than zero."]})
    fingerprint = _operation_hash(
        tenant=tenant.pk,
        amount=amount,
        method=method,
        paid_on=paid_on,
        reference=reference,
        notes=notes,
        advance=bool(advance),
        invoices=sorted(map(str, selection or [])),
    )
    # The operation id is reserved before anything else (see billing.operations).
    from .operations import reserve_payment_operation

    reserve_payment_operation(tenant.organization_id, operation_id)
    # Locks always go lease first, then invoices (deposits do the same), so two
    # money operations on one lease cannot wait on each other.
    lease_ids = {i for i in open_invoices(invoices).values_list("lease_id", flat=True) if i}
    single_active = None
    if leases is not None:
        active = list(leases.filter(status=Lease.Status.ACTIVE).values_list("pk", flat=True)[:2])
        if len(active) == 1:
            single_active = active[0]
            lease_ids.add(single_active)
    locked_leases = {
        lease.pk: lease
        for lease in Lease.objects.select_for_update().filter(pk__in=lease_ids).order_by("pk")
    }
    # Read the balances inside the locks so two people recording at once cannot both
    # fill the same invoice.
    locked = list(open_invoices(invoices).select_for_update(of=("self",)))
    # A repeat of an attempt that already went through waits here for the first one.
    earlier = _earlier_attempt(tenant, operation_id, fingerprint)
    if earlier is not None:
        return earlier, True
    owed = sum((invoice.balance for invoice in locked), Decimal("0"))
    if amount > owed and advance:
        # The lease to bill ahead: the one the open invoices belong to, else the
        # tenant's single active lease. Several candidates is a question for the person.
        owed_leases = {i.lease_id for i in locked if i.lease_id}
        if len(owed_leases) > 1:
            raise ValidationError(
                {"amount": ["These invoices belong to more than one lease. Pay them off first."]}
            )
        chosen = next(iter(owed_leases), single_active)
        if chosen is None:
            raise ValidationError(
                {"amount": ["There is no single active lease to bill ahead for."]}
            )
        if chosen not in locked_leases:
            raise ValidationError({"amount": ["The invoices just changed. Try again."]})
        locked += advance_invoices(
            locked_leases[chosen], amount - owed, timezone.localdate(), review=advance_review
        )
        owed = sum((invoice.balance for invoice in locked), Decimal("0"))
    if amount > owed:
        raise ValidationError(
            {
                "amount": [
                    f"This is more than the {owed} owed on open invoices. "
                    "Record up to that amount, or wait for the next invoice."
                    if owed
                    else "There are no open invoices to apply this payment to."
                ]
            }
        )
    remaining = amount
    payments = []
    for invoice in locked:
        if remaining <= 0:
            break
        part = min(remaining, invoice.balance)
        payments.append(
            record_payment(
                invoice=invoice,
                amount=part,
                method=method,
                paid_on=paid_on,
                reference=reference,
                notes=notes,
                recorded_by=recorded_by,
                operation_id=operation_id,
                operation_hash=fingerprint,
            )
        )
        remaining -= part
    return payments, False


@transaction.atomic
def void_invoice(invoice):
    invoice = Invoice.objects.select_for_update().get(pk=invoice.pk)
    if invoice.status == Invoice.Status.VOID:
        raise ValidationError({"status": ["This invoice is already void."]})
    if invoice.payments.filter(reversed_at__isnull=True).exists():
        raise ValidationError({"status": ["An invoice with payments cannot be voided."]})
    invoice.status = Invoice.Status.VOID
    invoice.voided_at = timezone.now()
    invoice.save(update_fields=["status", "voided_at", "updated_at"])
    smart_invoice.queue_refund_receipt(invoice)
    return invoice


def late_fee_follow_ups():
    return Invoice.objects.filter(
        charged_for__isnull=False, lines__kind=InvoiceLine.Kind.LATE_FEE
    ).exclude(status=Invoice.Status.VOID)


def apply_late_fees(organization, today=None, scope=None, touched=None):
    """Add each lease's late fee to unpaid rent invoices past their grace period.

    A fee is added at most once per invoice. Invoices already sent to ZRA
    cannot change, so their fee goes on a follow-up invoice instead.
    Returns how many were added.
    """
    today = today or timezone.localdate()
    candidates = (
        Invoice.objects.for_organization(organization)
        .filter(
            status__in=Invoice.UNPAID_STATUSES,
            lease__late_fee_percent__gt=0,
            period_start__isnull=False,
            # Grace days are never negative, so nothing due today or later qualifies.
            due_date__lt=today,
        )
        .exclude(lines__kind=InvoiceLine.Kind.LATE_FEE)
        .exclude(pk__in=late_fee_follow_ups().values("charged_for"))
        # An online payment still being confirmed may have been made on time;
        # the next run decides once Lenco answers (receipts use its date).
        .exclude(collection__status="pending")
        .select_related("lease", "tenant", "unit")
    )
    if scope is not None:
        candidates = scope.filter(candidates)
    added = 0
    for invoice in candidates:
        lease = invoice.lease
        if today <= invoice.due_date + timedelta(days=lease.late_fee_grace_days):
            continue
        fee = (lease.monthly_rent * lease.late_fee_percent / 100).quantize(CENT, ROUND_HALF_UP)
        with transaction.atomic():
            locked = Invoice.objects.select_for_update().get(pk=invoice.pk)
            if (
                locked.lines.filter(kind=InvoiceLine.Kind.LATE_FEE).exists()
                or late_fee_follow_ups().filter(charged_for=locked).exists()
            ):
                continue
            description = (
                f"Late fee · {lease.late_fee_percent.normalize()}%"
                f" after {lease.late_fee_grace_days} days"
            )
            if locked.fiscal_receipts.exclude(status="cancelled").exists():
                create_invoice(
                    organization=organization,
                    tenant=locked.tenant,
                    lease=lease,
                    unit=locked.unit,
                    issue_date=today,
                    due_date=today,
                    charged_for=locked,
                    lines=[
                        {
                            "kind": InvoiceLine.Kind.LATE_FEE,
                            "description": f"{description} on {locked.reference}",
                            "amount": fee,
                        }
                    ],
                )
            else:
                InvoiceLine.objects.create(
                    invoice=locked,
                    kind=InvoiceLine.Kind.LATE_FEE,
                    description=description,
                    amount=fee,
                )
                refresh_totals(locked)
        added += 1
        if touched is not None and invoice.unit_id:
            touched.add(invoice.unit.property_id)
    return added


def first_of_month(value):
    return date(value.year, value.month, 1)


def issue_upcoming_rent(organization, today=None):
    """Automatic billing: each month's rent goes out the workspace's lead days
    before the lease's due day. This month is included so a missed run, a new
    lease or a late joiner still gets billed; nothing is billed twice."""
    today = today or timezone.localdate()
    this_month = first_of_month(today)
    next_month = first_of_month(this_month + timedelta(days=32))
    return sum(
        generate_rent_invoices(
            organization, period, today=today, lead_days=organization.invoice_lead_days
        )[0]
        for period in (this_month, next_month)
    )
