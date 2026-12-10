"""Month checklist: who in one property paid one month's rent, recorded in one save.

Plan: docs/MONTH_PAYMENT_CHECKLIST_PLAN_2026_12_06.md.

A row is one rent obligation for the month: `invoice:<id>` when a live rent invoice for
it exists anywhere in the lease's renewal chain, else `lease:<id>` for the lease that
would be billed. Each ticked row carries one amount: it pays the month first, then the
same tenancy's later months in order (paid months skipped, missing months billed),
at most `MAX_FORWARD` months ahead. The whole batch is checked together before anything
is written, and recording repeats the check under locks: if the result differs from
what the manager reviewed, nothing is written.

Everything is read in a fixed number of queries for the property and the 13-month
window; rows, chains and allocations are worked out in memory.
"""

import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError

from apps.leases.models import Lease
from apps.notifications.actor_context import quiet_billing_notices
from apps.payments.models import Collection

from .models import Invoice, Payment
from .monthly_charges import load_charges, monthly_lines, monthly_signature, monthly_total
from .operations import reserve_payment_operation
from .services import _operation_hash, add_months, create_invoice, month_bounds, record_payment

MAX_SHEET_ROWS = 300
MAX_ROWS = 100
MAX_ALLOCATIONS = 400
MAX_FORWARD = 12
SCHEDULE_MONTHS = 3
ZERO = Decimal("0")


class ReviewChanged(APIException):
    status_code = 409
    default_detail = "Something changed since you reviewed. Review again before recording."
    default_code = "review_changed"


def _effective_end(lease):
    if lease.status == Lease.Status.ENDED and lease.ended_at:
        return min(lease.end_date, timezone.localtime(lease.ended_at).date())
    return lease.end_date


def eligible(lease, month):
    """Whether `lease` is billed rent for `month` (historical rules: ended leases too)."""
    first, last = month_bounds(month)
    return (
        lease.status in (Lease.Status.ACTIVE, Lease.Status.ENDED)
        and lease.start_date <= last
        and _effective_end(lease) >= first
        and (lease.billed_from is None or month >= lease.billed_from.replace(day=1))
    )


@dataclass
class Book:
    """Leases and rent invoices of one property for the month and the window after it."""

    month: object = None
    today: object = None
    leases: dict = field(default_factory=dict)  # pk -> Lease
    chain_of: dict = field(default_factory=dict)  # lease pk -> chain root pk
    invoices: dict = field(default_factory=dict)  # (chain, month) -> Invoice


def load_book(leases, invoices, property_id, month, today=None):
    """`leases`/`invoices` are querysets already limited to what the person may work on."""
    window_end = month_bounds(add_months(month, MAX_FORWARD))[1]
    rows = list(
        leases.filter(
            unit__property_id=property_id,
            status__in=(Lease.Status.ACTIVE, Lease.Status.ENDED),
            start_date__lte=window_end,
            end_date__gte=month,
        )
        .select_related("tenant", "unit", "organization")
        .order_by("pk")[: MAX_SHEET_ROWS * 4 + 1]
    )
    if len(rows) > MAX_SHEET_ROWS * 4:
        raise ValidationError({"property": ["This property has too many leases to list here."]})
    book = Book(
        month=month,
        today=today or timezone.localdate(),
        leases={lease.pk: lease for lease in rows},
    )
    # A renewal's parent may have ended before this month yet still hold its invoice.
    missing = {
        lease.renewal_of_id
        for lease in rows
        if lease.renewal_of_id and lease.renewal_of_id not in book.leases
    }
    parents = (
        list(leases.filter(pk__in=missing).select_related("tenant", "unit", "organization"))
        if missing
        else []
    )
    for parent in parents:
        book.leases[parent.pk] = parent
    load_charges(list(book.leases.values()), [add_months(month, n) for n in range(MAX_FORWARD + 1)])

    def root(pk):
        seen = set()
        while pk in book.leases and book.leases[pk].renewal_of_id in book.leases:
            if pk in seen:
                break
            seen.add(pk)
            pk = book.leases[pk].renewal_of_id
        return pk

    book.chain_of = {pk: root(pk) for pk in book.leases}
    for invoice in (
        invoices.filter(
            lease_id__in=list(book.leases),
            period_start__gte=month,
            period_start__lte=add_months(month, MAX_FORWARD),
            is_opening_balance=False,
        )
        .exclude(status=Invoice.Status.VOID)
        .annotate(
            payment_pending=Exists(
                Collection.objects.filter(
                    invoice_id=OuterRef("pk"), status=Collection.Status.PENDING
                )
            )
        )
        .order_by("pk")
    ):
        book.invoices.setdefault((book.chain_of[invoice.lease_id], invoice.period_start), invoice)
    return book


def _chains(book):
    chains = {}
    for pk, chain in book.chain_of.items():
        chains.setdefault(chain, []).append(book.leases[pk])
    return chains


def _billing_lease(members, month):
    """The chain's lease billed for `month`: the one running on its first day, else the
    earliest that is billed for it. None when no lease of the chain is."""
    candidates = sorted(
        (lease for lease in members if eligible(lease, month)), key=lambda x: (x.start_date, x.pk)
    )
    running = [lease for lease in candidates if lease.start_date <= month]
    return (running or candidates or [None])[-1 if running else 0]


def _slot(book, members, chain, month):
    """What this chain owes for `month`: ('invoice', inv) | ('new', lease) | None.

    A month counts only when a lease of the chain is billed for it (inside its effective
    dates, from `billed_from`), and a month after the current one only when that lease
    is active. This holds for an invoice that already exists too: an invoice left over
    after a lease ended early is not paid from here.
    """
    lease = _billing_lease(members, month)
    if lease is None:
        return None
    if month > book.today.replace(day=1) and lease.status != Lease.Status.ACTIVE:
        return None
    invoice = book.invoices.get((chain, month))
    return ("invoice", invoice) if invoice is not None else ("new", lease)


def sheet_rows(book):
    """One row per rent obligation in the book's month, in unit then tenant order."""
    chains = _chains(book)
    rows = []
    for chain, members in chains.items():
        slot = _slot(book, members, chain, book.month)
        if slot is None:
            continue
        kind, target = slot
        lease = book.leases[target.lease_id] if kind == "invoice" else target
        rows.append(
            {
                "row": f"{kind if kind == 'invoice' else 'lease'}:{target.public_id}",
                "chain": chain,
                "lease": lease,
                "invoice": target if kind == "invoice" else None,
            }
        )
    if len(rows) > MAX_SHEET_ROWS:
        raise ValidationError(
            {"property": [f"This property has more than {MAX_SHEET_ROWS} tenancies this month."]}
        )
    rows.sort(key=lambda r: (r["lease"].unit.name, r["lease"].tenant.full_name, r["row"]))
    return rows


def _walk(book, members, chain, today, start):
    """Forward months after `start` that can take money, in order, up to MAX_FORWARD.

    Yields (month, kind, target, balance). Paid months are skipped. Stops (yielding
    ('blocked', month)) at a month with an online payment pending, and quietly at the
    end of the tenancy or where a future month has no active lease.
    """
    for step in range(1, MAX_FORWARD + 1):
        month = add_months(start, step)
        slot = _slot(book, members, chain, month)
        if slot is None:
            return
        kind, target = slot
        if kind == "invoice":
            if target.payment_pending:
                yield (month, "blocked", target, ZERO)
                return
            if target.status == Invoice.Status.PAID:
                continue
            yield (month, "invoice", target, target.balance)
        else:
            yield (month, "new", target, monthly_total(target, month))


def describe(book, today=None):
    """The sheet: rows with what is owed now and the next payable months."""
    today = today or timezone.localdate()
    chains = _chains(book)
    out = []
    for row in sheet_rows(book):
        lease, invoice = row["lease"], row["invoice"]
        if invoice is None:
            status, paid, owed = "not_billed", ZERO, monthly_total(lease, book.month)
        elif invoice.payment_pending:
            status, paid, owed = "pending", invoice.amount_paid, invoice.balance
        else:
            status = {
                Invoice.Status.PAID: "paid",
                Invoice.Status.PARTIALLY_PAID: "part_paid",
            }.get(invoice.status, "not_paid")
            paid, owed = invoice.amount_paid, invoice.balance
        ahead = []
        for month, kind, _, balance in _walk(
            book, chains[row["chain"]], row["chain"], today, book.month
        ):
            if kind == "blocked" or len(ahead) == SCHEDULE_MONTHS:
                break
            ahead.append({"month": month, "balance": balance})
        out.append(
            {
                "row": row["row"],
                "unit": lease.unit.name,
                "tenant": lease.tenant.full_name,
                "lease": lease.reference,
                "rent": lease.monthly_rent,
                "monthly_total": monthly_total(lease, book.month),
                "invoice": invoice.reference if invoice else None,
                "status": status,
                "paid": paid,
                "owed": owed,
                "ahead": ahead,
            }
        )
    return out


def plan_batch(book, rows, *, send_receipts, today=None):
    """Allocate every submitted row; check the batch as a whole. Writes nothing.

    Returns (results, errors). `results` follows the canonical (sorted) row order;
    each has `allocations` [{month, kind, target, applied, balance_after, notify}].
    """
    today = today or timezone.localdate()
    this_month = today.replace(day=1)
    by_id = {row["row"]: row for row in sheet_rows(book)}
    chains = _chains(book)
    errors, results, owners = [], [], {}
    total_allocations = 0
    for submitted in sorted(rows, key=lambda r: r["row"]):
        key, amount = submitted["row"], submitted["amount"]
        row = by_id.get(key)
        label = key
        if row is None:
            errors.append(
                f"A ticked tenancy is no longer in this property's list for {book.month:%B %Y}"
                " (it was billed or changed since the list loaded). Review again."
            )
            continue
        lease = row["lease"]
        label = f"{lease.unit.name} · {lease.tenant.full_name}"
        if amount <= 0:
            errors.append(f"{label}: enter an amount above zero.")
            continue
        allocations, remaining = [], amount
        invoice = row["invoice"]
        if invoice is not None and invoice.payment_pending:
            errors.append(f"{label}: an online payment for {book.month:%B %Y} is being confirmed.")
            continue
        first = (
            ("invoice", invoice, invoice.balance)
            if invoice is not None
            else ("new", lease, monthly_total(lease, book.month))
        )
        steps = [(book.month, *first)] + list(
            _walk(book, chains[row["chain"]], row["chain"], today, book.month)
        )
        problem = None
        for month, kind, target, balance in steps:
            if remaining <= 0:
                break
            if kind == "blocked":
                problem = f"an online payment for {month:%B %Y} is being confirmed"
                break
            if balance <= 0:
                continue
            applied = min(remaining, balance)
            allocations.append(
                {
                    "month": month,
                    "kind": kind,
                    "target": target,
                    "applied": applied,
                    "balance_after": balance - applied,
                    "notify": send_receipts and month >= this_month,
                }
            )
            remaining -= applied
        if problem and remaining > 0:
            errors.append(f"{label}: {problem}. Record up to {amount - remaining}.")
            continue
        if remaining > 0:
            fits = amount - remaining
            errors.append(
                f"{label}: only {fits} can be applied (this month and up to {MAX_FORWARD} "
                "months ahead, within the lease). Record a smaller amount."
            )
            continue
        clash = None
        for allocation in allocations:
            owner = owners.setdefault((row["chain"], allocation["month"]), (key, label))
            if owner[0] != key:
                clash = f"{label} and {owner[1]} (another row) both pay {allocation['month']:%B %Y}"
                break
        if clash:
            errors.append(f"{clash}. Untick one of them.")
            continue
        total_allocations += len(allocations)
        results.append({**submitted, "label": label, "lease": lease, "allocations": allocations})
    if total_allocations > MAX_ALLOCATIONS:
        errors.append(
            f"This covers {total_allocations} months in one save; the most is "
            f"{MAX_ALLOCATIONS}. Record it in parts."
        )
    return results, errors


def review_hash(property_id, month, send_receipts, results):
    """A fingerprint of exactly what will be written. Optimistic state equality: record
    recomputes it under locks and refuses on any difference. Not a proof of review."""
    body = {
        "property": property_id,
        "month": str(month),
        "send_receipts": bool(send_receipts),
        "rows": [
            [
                r["row"],
                str(r["paid_on"]),
                r["method"],
                r["reference"],
                [
                    [
                        str(a["month"]),
                        a["kind"],
                        a["target"].pk,
                        str(a["applied"]),
                        str(a["balance_after"]),
                        bool(a["notify"]),
                        monthly_signature(a["target"], a["month"]) if a["kind"] == "new" else [],
                    ]
                    for a in r["allocations"]
                ],
            ]
            for r in results
        ],
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def check_month(month, today=None):
    """Refuse a month later than next month, before any calendar arithmetic on it."""
    today = today or timezone.localdate()
    if month > add_months(today.replace(day=1), 1):
        raise ValidationError({"month": ["Choose this month, next month or an earlier month."]})


def check_request(month, rows, send_receipts, today=None):
    today = today or timezone.localdate()
    this_month = today.replace(day=1)
    check_month(month, today)
    if send_receipts and month != this_month:
        raise ValidationError({"send_receipts": ["Receipts are only sent for the current month."]})
    if not rows or len(rows) > MAX_ROWS:
        raise ValidationError({"rows": [f"Tick between 1 and {MAX_ROWS} tenants."]})
    keys = [row["row"] for row in rows]
    if len(set(keys)) != len(keys):
        raise ValidationError({"rows": ["A tenancy is listed more than once."]})


def preview(*, leases, invoices, property_id, month, rows, send_receipts, today=None):
    check_request(month, rows, send_receipts, today)
    book = load_book(leases, invoices, property_id, month, today)
    results, errors = plan_batch(book, rows, send_receipts=send_receipts, today=today)
    return results, errors, review_hash(property_id, month, send_receipts, results)


@transaction.atomic
def record_month(
    *,
    organization,
    leases,
    invoices,
    property_id,
    month,
    rows,
    send_receipts,
    review,
    operation_id,
    recorded_by=None,
    today=None,
):
    """Record the reviewed batch, all or nothing. Returns (payments, replayed)."""
    today = today or timezone.localdate()
    check_request(month, rows, send_receipts, today)
    canonical = sorted(
        (
            [
                r["row"],
                str(r["amount"]),
                str(r["paid_on"]),
                r["method"],
                r["reference"],
            ]
            for r in rows
        ),
    )
    fingerprint = _operation_hash(
        kind="month-checklist",
        property=property_id,
        month=month,
        send_receipts=bool(send_receipts),
        rows=canonical,
        review=review,
    )
    reserve_payment_operation(organization.pk, operation_id)
    earlier = list(
        Payment.objects.filter(organization=organization, operation_id=operation_id).order_by("pk")
    )
    if earlier:
        if {p.operation_hash for p in earlier} != {fingerprint}:
            raise ValidationError(
                {
                    "operation_id": [
                        "This was already recorded with different details. "
                        "Check the receipts before trying again."
                    ]
                }
            )
        return earlier, True
    # Locks: every lease of the property's tenancies in this window (renewal parents
    # included), in id order; then their invoices for the window, in id order. The
    # organization row is locked last, by the reference numbering.
    first_look = load_book(leases, invoices, property_id, month, today)
    lease_ids = sorted(first_look.leases)
    list(Lease.objects.select_for_update().filter(pk__in=lease_ids).order_by("pk"))
    list(
        Invoice.objects.select_for_update(of=("self",))
        .filter(
            lease_id__in=lease_ids,
            period_start__gte=month,
            period_start__lte=add_months(month, MAX_FORWARD),
        )
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    book = load_book(leases, invoices, property_id, month, today)
    if set(book.leases) - set(lease_ids):
        raise ReviewChanged()
    results, errors = plan_batch(book, rows, send_receipts=send_receipts, today=today)
    if errors:
        raise ValidationError({"rows": errors})
    if review_hash(property_id, month, send_receipts, results) != review:
        raise ReviewChanged()
    this_month = today.replace(day=1)
    payments = []
    with quiet_billing_notices({"billing.invoice"}):
        for result in results:
            for allocation in result["allocations"]:
                target, when = allocation["target"], allocation["month"]
                if allocation["kind"] == "new":
                    lease = target
                    past = when < this_month
                    target = create_invoice(
                        organization=lease.organization,
                        tenant=lease.tenant,
                        lease=lease,
                        period_start=when,
                        issue_date=when if past else today,
                        due_date=when.replace(day=lease.rent_due_day)
                        if past
                        else max(when.replace(day=lease.rent_due_day), today),
                        lines=monthly_lines(lease, when),
                        fiscal=not past,
                    )
                labels = set() if allocation["notify"] else {"billing.payment"}
                with quiet_billing_notices(labels):
                    payments.append(
                        record_payment(
                            invoice=target,
                            amount=allocation["applied"],
                            method=result["method"],
                            paid_on=result["paid_on"],
                            reference=result["reference"],
                            recorded_by=recorded_by,
                            operation_id=operation_id,
                            operation_hash=fingerprint,
                        )
                    )
    return payments, False
