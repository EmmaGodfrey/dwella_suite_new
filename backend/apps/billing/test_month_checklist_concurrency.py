"""Month checklist under real PostgreSQL row and advisory locks (skipped elsewhere)."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier, Event

import pytest
from django.db import OperationalError, close_old_connections, connection, transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.billing.tests import THIS_MONTH, make_lease
from apps.leases.models import Lease
from apps.organizations.models import Organization

from . import checklist
from .history import record_tenant_history
from .models import Invoice, Payment
from .operations import reserve_payment_operation
from .services import add_months, record_tenant_payment

pytestmark = pytest.mark.django_db(transaction=True)
postgres_only = pytest.mark.skipif(connection.vendor != "postgresql", reason="Needs real locks")


@pytest.fixture
def house():
    org = Organization.objects.create(name="Concurrent Estates")
    a = make_lease(org, unit_name="2A", phone="+260974100001", rent="1000.00")
    b = make_lease(org, unit_name="2B", phone="+260974100002", rent="1000.00")
    return org, a, b


def scoped():
    return Lease.objects.all(), Invoice.objects.all()


def row_for(org, lease, month=THIS_MONTH):
    leases, invoices = scoped()
    book = checklist.load_book(leases, invoices, lease.unit.property_id, month)
    return next(r["row"] for r in checklist.sheet_rows(book) if r["lease"].pk == lease.pk)


def line(row, amount):
    return {
        "row": row,
        "amount": Decimal(amount),
        "paid_on": timezone.localdate(),
        "method": "cash",
        "reference": "",
    }


def checklist_call(org, lease, rows, operation_id, month=THIS_MONTH):
    leases, invoices = scoped()
    _, errors, review = checklist.preview(
        leases=leases,
        invoices=invoices,
        property_id=lease.unit.property_id,
        month=month,
        rows=rows,
        send_receipts=False,
    )
    assert not errors, errors

    def run():
        return checklist.record_month(
            organization=org,
            leases=leases,
            invoices=invoices,
            property_id=lease.unit.property_id,
            month=month,
            rows=rows,
            send_receipts=False,
            review=review,
            operation_id=operation_id,
        )

    return run


def in_thread(fn, start=None):
    close_old_connections()
    try:
        if start is not None:
            start.wait(10)
        return ("ok", fn())
    except APIException as error:  # business refusals are fine
        return ("refused", type(error).__name__)
    except OperationalError as error:
        return ("db-error", str(error))
    finally:
        connection.close()


@postgres_only
def test_a_held_operation_makes_a_second_request_with_that_id_wait(house):
    org, a, b = house
    op = uuid.uuid4()
    run_b = checklist_call(org, b, [line(row_for(org, b), "1000.00")], op)
    held, release = Event(), Event()

    def hold():
        close_old_connections()
        try:
            with transaction.atomic():
                reserve_payment_operation(org.pk, op)
                held.set()
                assert release.wait(10)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(hold)
        assert held.wait(5)
        second = pool.submit(in_thread, run_b)
        # Still waiting on the reservation while the first holds it.
        with pytest.raises(TimeoutError):
            second.result(timeout=1.5)
        release.set()
        holder.result(timeout=10)
        assert second.result(timeout=10)[0] == "ok"


@postgres_only
@pytest.mark.parametrize("attempt", range(5))
def test_same_operation_id_with_different_tenants_writes_one_batch(house, attempt):
    org, a, b = house
    op = uuid.uuid4()
    run_a = checklist_call(org, a, [line(row_for(org, a), "1000.00")], op)
    run_b = checklist_call(org, b, [line(row_for(org, b), "1000.00")], op)
    start = Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [
            f.result(timeout=30)
            for f in [pool.submit(in_thread, run_a, start), pool.submit(in_thread, run_b, start)]
        ]
    assert sorted(kind for kind, _ in outcomes) == ["ok", "refused"], outcomes
    tenants = set(Payment.objects.filter(operation_id=op).values_list("tenant_id", flat=True))
    assert len(tenants) == 1


@postgres_only
@pytest.mark.parametrize("attempt", range(5))
def test_checklist_and_other_payment_tools_never_deadlock_or_overpay(house, attempt):
    org, a, b = house
    leases, invoices = scoped()
    checklist_run = checklist_call(
        org,
        a,
        [line(row_for(org, a), "3000.00"), line(row_for(org, b), "2000.00")],
        uuid.uuid4(),
    )

    def tenant_payment():
        return record_tenant_payment(
            tenant=a.tenant,
            invoices=invoices.filter(tenant=a.tenant),
            amount=Decimal("1000.00"),
            method="cash",
            paid_on=timezone.localdate(),
            operation_id=uuid.uuid4(),
            advance=True,
            leases=leases.filter(tenant=a.tenant),
        )

    def history():
        month = add_months(THIS_MONTH, -1)
        return record_tenant_history(
            tenant=b.tenant,
            rows=[
                {
                    "month": month,
                    "amount": Decimal("1000.00"),
                    "paid_on": month,
                    "method": "cash",
                    "reference": "",
                    "notes": "",
                }
            ],
            leases=leases,
            invoices=invoices,
            operation_id=uuid.uuid4(),
        )

    start = Barrier(3)
    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes = [
            f.result(timeout=60)
            for f in [
                pool.submit(in_thread, fn, start) for fn in (checklist_run, tenant_payment, history)
            ]
        ]
    assert not [o for o in outcomes if o[0] == "db-error"], outcomes
    assert not Invoice.objects.filter(amount_paid__gt=F("total")).exists()
    live = Invoice.objects.exclude(status=Invoice.Status.VOID).filter(period_start__isnull=False)
    assert live.count() == len(set(live.values_list("lease_id", "period_start")))
