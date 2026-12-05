import uuid

import pytest

from apps.billing.models import Payment
from apps.billing.tests import make_lease, member_client
from apps.leases.models import Lease
from apps.organizations.models import Organization

pytestmark = pytest.mark.django_db


def test_history_does_not_silently_choose_between_two_units_for_one_tenant():
    org = Organization.objects.create(name="History ambiguity review")
    client = member_client(org, "landlord", "history-ambiguity-review-owner")
    first = make_lease(org, unit_name="A1", rent="1000")
    second = make_lease(org, unit_name="A2", phone="+260974123389", rent="2000")
    Lease.objects.filter(pk=second.pk).update(tenant=first.tenant)
    month = first.start_date.replace(day=1)
    response = client.post(
        "/api/v1/billing/payments/history/",
        {
            "tenant": str(first.tenant.public_id),
            "operation_id": str(uuid.uuid4()),
            "rows": [
                {
                    "month": month.strftime("%Y-%m"),
                    "amount": "1000.00",
                    "paid_on": month.isoformat(),
                    "method": "cash",
                }
            ],
        },
        format="json",
    )
    assert response.status_code == 400, response.json()
    assert not Payment.objects.filter(tenant=first.tenant).exists()


def test_history_does_not_create_future_rent_after_early_termination():
    from django.utils import timezone

    from apps.billing.models import Invoice
    from apps.billing.services import add_months
    from apps.leases.services import end_lease

    org = Organization.objects.create(name="Ended history review")
    client = member_client(org, "landlord", "ended-history-review-owner")
    lease = make_lease(org, rent="1000")
    end_lease(lease)
    month = add_months(timezone.localdate().replace(day=1), 1)
    response = client.post(
        "/api/v1/billing/payments/history/",
        {
            "tenant": str(lease.tenant.public_id),
            "operation_id": str(uuid.uuid4()),
            "rows": [
                {
                    "month": month.strftime("%Y-%m"),
                    "amount": "1000.00",
                    "paid_on": timezone.localdate().isoformat(),
                    "method": "cash",
                }
            ],
        },
        format="json",
    )
    assert response.status_code == 400, response.json()
    assert not Invoice.objects.filter(lease=lease, period_start=month).exists()


def test_outside_month_message_does_not_claim_the_tenant_has_no_lease():
    org = Organization.objects.create(name="History message review")
    client = member_client(org, "landlord", "history-message-review-owner")
    lease = make_lease(org)
    response = client.post(
        "/api/v1/billing/payments/history/preview/",
        {
            "tenant": str(lease.tenant.public_id),
            "rows": [
                {"month": "2020-01", "amount": "1000.00", "paid_on": "2020-01-05", "method": "cash"}
            ],
        },
        format="json",
    )
    assert response.status_code == 200
    message = response.json()["response_data"]["rows"][0]["error"]
    assert "No lease covers" in message and "Choose a month within" in message
    assert "no signed or ended lease" not in message


def test_history_preview_query_count_stays_flat_for_36_months():
    from decimal import Decimal

    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from django.utils import timezone

    from apps.billing.history import plan_history
    from apps.billing.models import Invoice
    from apps.billing.services import add_months

    org = Organization.objects.create(name="Bounded history review")
    lease = make_lease(org, rent="1000")
    today = timezone.localdate()
    months = [add_months(today.replace(day=1), -n) for n in range(36)]
    Lease.objects.filter(pk=lease.pk).update(start_date=months[-1])
    Invoice.objects.bulk_create(
        [
            Invoice(
                organization=org,
                tenant=lease.tenant,
                unit=lease.unit,
                lease=lease,
                reference=f"TEST-{n}",
                period_start=month,
                issue_date=month,
                due_date=month,
                total=Decimal("1000"),
            )
            for n, month in enumerate(months)
        ]
    )
    measurements = []
    for size in (1, 36):
        rows = [{"month": month, "amount": Decimal("1000")} for month in months[:size]]
        with CaptureQueriesContext(connection) as queries:
            plan = plan_history(
                tenant=lease.tenant,
                rows=rows,
                leases=Lease.objects.filter(organization=org),
                invoices=Invoice.objects.filter(organization=org),
            )
        assert len(plan) == size and all("error" not in item for item in plan)
        measurements.append(len(queries))
    assert measurements == [2, 2], measurements


@pytest.mark.parametrize("offset,should_queue", [(-1, False), (0, True), (1, True)])
def test_catchup_keeps_normal_fiscal_handling_for_current_and_future_rent(
    monkeypatch, offset, should_queue
):
    from unittest.mock import Mock

    from django.utils import timezone

    from apps.billing.services import add_months

    org = Organization.objects.create(name="Fiscal routing review")
    client = member_client(org, "landlord", "fiscal-routing-review-owner")
    lease = make_lease(org, rent="1000")
    month = add_months(timezone.localdate().replace(day=1), offset)
    queue = Mock()
    monkeypatch.setattr("apps.billing.services.smart_invoice.queue_sale_receipt", queue)
    response = client.post(
        "/api/v1/billing/payments/history/",
        {
            "tenant": str(lease.tenant.public_id),
            "operation_id": str(uuid.uuid4()),
            "rows": [
                {
                    "month": month.strftime("%Y-%m"),
                    "amount": "1000.00",
                    "paid_on": timezone.localdate().isoformat(),
                    "method": "cash",
                }
            ],
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    assert queue.called == should_queue


@pytest.mark.parametrize("tail", ["", "preview/", "file/"])
def test_history_endpoints_require_manager_access(tail):
    from rest_framework.test import APIClient

    org = Organization.objects.create(name="History permissions review")
    tenant_client = member_client(org, "tenant", "history-tenant-review")
    path = "/api/v1/billing/payments/history/" + tail
    assert APIClient().post(path, {}, format="json").status_code in (401, 403)
    assert tenant_client.post(path, {}, format="json").status_code == 403
