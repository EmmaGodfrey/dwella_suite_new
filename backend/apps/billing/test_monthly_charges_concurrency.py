from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier, Event

import pytest
from django.db import close_old_connections, connection, transaction
from rest_framework.exceptions import ValidationError

from apps.leases.models import Lease
from apps.organizations.models import Organization

from .models import Invoice, MonthlyCharge
from .monthly_charges import save_charge
from .services import generate_rent_invoices
from .tests import THIS_MONTH, make_lease

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Real row locks"),
]


def test_same_named_charge_created_concurrently_is_recorded_once():
    org = Organization.objects.create(name="Charge concurrency")
    lease = make_lease(org)
    start = Barrier(2)

    def create():
        close_old_connections()
        try:
            start.wait(10)
            with transaction.atomic():
                locked = Lease.objects.select_for_update().get(pk=lease.pk)
                save_charge(
                    locked,
                    {
                        "name": "Water",
                        "kind": "utility",
                        "amount": Decimal("100"),
                        "start_month": THIS_MONTH,
                    },
                )
            return "created"
        except ValidationError:
            return "refused"
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create), pool.submit(create)]
        assert sorted(f.result(timeout=20) for f in futures) == ["created", "refused"]
    assert MonthlyCharge.objects.filter(lease=lease).count() == 1


def test_generator_waits_for_charge_edit_and_uses_committed_schedule():
    org = Organization.objects.create(name="Generator charge lock")
    lease = make_lease(org, rent="1000")
    ready = Event()

    def generate():
        close_old_connections()
        try:
            ready.set()
            return generate_rent_invoices(org, THIS_MONTH)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            locked = Lease.objects.select_for_update().get(pk=lease.pk)
            save_charge(
                locked,
                {
                    "name": "Water",
                    "kind": "utility",
                    "amount": Decimal("150"),
                    "start_month": THIS_MONTH,
                },
            )
            future = pool.submit(generate)
            assert ready.wait(5)
            with pytest.raises(TimeoutError):
                future.result(timeout=0.5)
        assert future.result(timeout=15) == (1, 0)
    assert Invoice.objects.get(lease=lease).total == Decimal("1150")
