"""Spreadsheet operations share the existing payment reservation and lock order."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

import pytest
from django.db import connection
from django.db.models import F
from django.utils import timezone

from apps.leases.models import Lease
from apps.organizations.models import Organization
from apps.tenants.models import Tenant

from . import bulk_history
from .history import record_tenant_history
from .models import Invoice, Payment
from .services import record_payment, record_tenant_payment
from .test_month_checklist import bill
from .test_month_checklist_concurrency import checklist_call, in_thread, line, row_for
from .tests import THIS_MONTH, make_lease

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Needs real PostgreSQL locks"),
]


@pytest.fixture
def house():
    org = Organization.objects.create(name="Bulk concurrent estates")
    a = make_lease(org, unit_name="A", phone="+260974001001", rent="1000.00")
    b = make_lease(org, unit_name="B", phone="+260974001002", rent="1000.00")
    return org, a, b


def bulk_call(org, leases, op):
    rows = [
        {
            "nrc": "",
            "phone": lease.tenant.phone_number,
            "property": "",
            "unit": "",
            "month": THIS_MONTH,
            "amount": Decimal("1000.00"),
            "paid_on": timezone.localdate(),
            "method": "cash",
            "reference": "",
            "notes": "",
        }
        for lease in leases
    ]
    scope = {
        "tenants": Tenant.objects.for_organization(org),
        "leases": Lease.objects.for_organization(org),
        "invoices": Invoice.objects.for_organization(org),
    }
    book = bulk_history.load_book(rows=rows, **scope)
    plans = bulk_history.plan(rows, book)
    assert not any("error" in plan for plan in plans), plans
    review = bulk_history.review_hash(rows, plans)
    return lambda: bulk_history.record(
        organization=org,
        rows=rows,
        review=review,
        operation_id=op,
        recorded_by=None,
        **scope,
    )


def race(*calls):
    start = Barrier(len(calls))
    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        results = [
            future.result(timeout=30)
            for future in [pool.submit(in_thread, call, start) for call in calls]
        ]
    assert not [r for r in results if r[0] == "db-error"], results
    assert not Invoice.objects.filter(amount_paid__gt=F("total")).exists()
    live = Invoice.objects.exclude(status="void").filter(period_start=THIS_MONTH)
    keys = list(live.values_list("lease_id", "period_start"))
    assert len(keys) == len(set(keys))
    return results


@pytest.mark.parametrize("attempt", range(3))
def test_same_operation_disjoint_tenants_writes_one_batch(house, attempt):
    org, a, b = house
    op = uuid.uuid4()
    results = race(bulk_call(org, [a], op), bulk_call(org, [b], op))
    assert sorted(r[0] for r in results) == ["ok", "refused"]
    assert Payment.objects.filter(operation_id=op).count() == 1


@pytest.mark.parametrize("attempt", range(3))
def test_same_operation_across_bulk_and_checklist_disjoint_rows_is_reserved(house, attempt):
    org, a, b = house
    op = uuid.uuid4()
    results = race(
        bulk_call(org, [a], op),
        checklist_call(
            org,
            b,
            [line(row_for(org, b), "1000.00")],
            op,
        ),
    )
    assert sorted(r[0] for r in results) == ["ok", "refused"]
    assert Payment.objects.filter(operation_id=op).count() == 1


@pytest.mark.parametrize("other", ["bulk", "history", "checklist", "single", "advance"])
@pytest.mark.parametrize("attempt", range(2))
def test_overlapping_tools_do_not_deadlock_duplicate_or_overpay(house, other, attempt):
    org, a, b = house
    invoice = bill(a, THIS_MONTH)
    primary = bulk_call(org, [a, b], uuid.uuid4())
    if other == "bulk":
        secondary = bulk_call(org, [b, a], uuid.uuid4())
    elif other == "checklist":
        secondary = checklist_call(org, a, [line(row_for(org, a), "1000.00")], uuid.uuid4())
    elif other == "single":

        def secondary():
            return record_payment(
                invoice=invoice,
                amount=Decimal("1000.00"),
                method="cash",
                paid_on=timezone.localdate(),
            )
    elif other == "advance":

        def secondary():
            return record_tenant_payment(
                tenant=a.tenant,
                invoices=Invoice.objects.filter(tenant=a.tenant),
                leases=Lease.objects.filter(tenant=a.tenant),
                advance=True,
                amount=Decimal("1000.00"),
                method="cash",
                paid_on=timezone.localdate(),
                operation_id=uuid.uuid4(),
            )
    else:

        def secondary():
            return record_tenant_history(
                tenant=a.tenant,
                rows=[
                    {
                        "month": THIS_MONTH,
                        "amount": Decimal("1000.00"),
                        "paid_on": timezone.localdate(),
                        "method": "cash",
                        "reference": "",
                        "notes": "",
                    }
                ],
                leases=Lease.objects.all(),
                invoices=Invoice.objects.all(),
                operation_id=uuid.uuid4(),
            )

    results = race(primary, secondary)
    assert any(r[0] == "ok" for r in results), results
