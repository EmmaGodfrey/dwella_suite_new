import uuid
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from apps.leases.models import Lease
from apps.notifications.models import OperationalDelivery
from apps.organizations.models import Organization

from .models import Invoice, Payment
from .services import add_months, record_payment
from .test_month_checklist import bill
from .test_tenant_payments import pending_collection
from .tests import THIS_MONTH, make_lease, member_client

pytestmark = pytest.mark.django_db
BASE = "/api/v1/billing/payments/history/bulk/"
LAST_MONTH = add_months(THIS_MONTH, -1)


@pytest.fixture
def house():
    org = Organization.objects.create(name="Bulk history estates")
    client = member_client(org, "landlord", "bulk-owner")
    a = make_lease(org, rent="1000.00", phone="+260974000001")
    b = make_lease(org, unit_name="2B", rent="1500.00", phone="+260974000002")
    b.tenant.national_id = "654321/10/1"
    b.tenant.save(update_fields=["national_id"])
    return org, client, a, b


def row(lease, **extra):
    return {
        "nrc": lease.tenant.national_id,
        "month": f"{LAST_MONTH:%Y-%m}",
        "amount": str(lease.monthly_rent),
        "paid_on": str(timezone.localdate()),
        "method": "cash",
        **extra,
    }


def preview(client, rows):
    return client.post(BASE + "preview/", {"rows": rows}, format="json")


def data(response):
    assert response.status_code == 200, response.content
    return response.json()["response_data"]


def record(client, rows, review=None, operation=None):
    review = review if review is not None else data(preview(client, rows))["review"]
    return client.post(
        BASE + "record/",
        {
            "rows": rows,
            "review": review,
            "operation_id": str(operation or uuid.uuid4()),
        },
        format="json",
    )


def test_many_tenants_and_months_are_atomic_quiet_and_keep_payment_details(house):
    org, client, a, b = house
    rows = [
        row(a),
        row(b, method="mobile_money", reference="MM-9"),
        row(a, month=f"{THIS_MONTH:%Y-%m}", amount="200.00"),
    ]
    result = data(preview(client, rows))
    assert result["ok"] and result["new_invoices"] == 3
    assert Decimal(str(result["total"])) == Decimal("2700.00")
    assert [r["tenant"] for r in result["rows"]] == [
        a.tenant.full_name,
        b.tenant.full_name,
        a.tenant.full_name,
    ]
    assert not Payment.objects.exists()
    OperationalDelivery.objects.all().delete()
    response = record(client, rows, result["review"])
    assert response.status_code == 201, response.content
    payments = list(Payment.objects.filter(organization=org).order_by("pk"))
    assert len(payments) == 3 and payments[1].reference == "MM-9"
    assert payments[1].method == "mobile_money" and all(p.recorded_by for p in payments)
    assert Invoice.objects.get(lease=a, period_start=THIS_MONTH).balance == Decimal("800.00")
    assert not OperationalDelivery.objects.exists()


def test_phone_only_local_format_and_nrc_formatting(house):
    _, client, a, b = house
    result = data(
        preview(client, [row(a, nrc=" 123456-10-1 "), row(b, nrc="", phone="097 400 0002")])
    )
    assert result["ok"]
    assert result["rows"][1]["tenant"] == b.tenant.full_name


def test_duplicate_nrc_needs_phone_and_conflicting_identifiers_never_match(house):
    _, client, a, b = house
    b.tenant.national_id = a.tenant.national_id
    b.tenant.save(update_fields=["national_id"])
    assert not data(preview(client, [row(a)]))["ok"]
    assert data(preview(client, [row(a, phone=a.tenant.phone_number)]))["ok"]
    b.tenant.national_id = "654321/10/1"
    b.tenant.save(update_fields=["national_id"])
    assert not data(preview(client, [row(a, phone=b.tenant.phone_number)]))["ok"]


def test_non_nrc_identity_does_not_match_as_nrc_but_can_use_phone(house):
    _, client, a, _ = house
    a.tenant.identity_type = "passport"
    a.tenant.save(update_fields=["identity_type"])
    assert not data(preview(client, [row(a)]))["ok"]
    assert data(preview(client, [row(a, nrc="", phone=a.tenant.phone_number)]))["ok"]


def test_ambiguous_units_need_property_unit_and_wrong_names_refuse(house):
    _, client, a, b = house
    Lease.objects.filter(pk=b.pk).update(tenant=a.tenant)
    rows = [row(a)]
    result = data(preview(client, rows))
    assert not result["ok"] and "Property and Unit" in result["rows"][0]["error"]
    assert data(
        preview(client, [row(a, property=a.unit.property.name.lower(), unit=a.unit.name.lower())])
    )["ok"]
    assert not data(preview(client, [row(a, unit="does not exist")]))["ok"]


def test_duplicate_obligation_with_nrc_and_phone_is_refused(house):
    _, client, a, _ = house
    result = data(
        preview(
            client,
            [row(a, amount="100"), row(a, nrc="", phone=a.tenant.phone_number, amount="100")],
        )
    )
    assert not result["ok"] and all("same tenant" in r["error"] for r in result["rows"])


@pytest.mark.parametrize(
    "change",
    [
        {"amount": "999999.00"},
        {"month": "9999-12"},
        {"nrc": "999999/99/9"},
        {"property": "not assigned"},
    ],
)
def test_one_bad_row_prevents_the_whole_batch(house, change):
    _, client, a, b = house
    rows = [row(a), row(b, **change)]
    assert not data(preview(client, rows))["ok"]
    assert record(client, rows, "0" * 64).status_code == 409
    assert not Payment.objects.exists()
    assert not Invoice.objects.filter(period_start=LAST_MONTH).exists()


@pytest.mark.parametrize(
    "change",
    [
        {"amount": "0"},
        {"amount": "NaN"},
        {"amount": "1.111"},
        {"method": "barter"},
        {"paid_on": "2099-01-01"},
        {"month": "bad"},
        {"nrc": ""},
        {"phone": "hello"},
        {"reference": "x" * 81},
    ],
)
def test_malformed_rows_are_400(house, change):
    _, client, a, _ = house
    assert preview(client, [row(a, **change)]).status_code == 400


def test_stale_review_and_tampered_rows_require_another_review(house):
    _, client, a, b = house
    rows = [row(a), row(b)]
    accepted = data(preview(client, rows))["review"]
    invoice = bill(b, LAST_MONTH)
    record_payment(
        invoice=invoice, amount=Decimal("100"), method="cash", paid_on=timezone.localdate()
    )
    before = Payment.objects.count()
    assert record(client, rows, accepted).status_code == 409
    assert Payment.objects.count() == before
    fresh = [row(a, amount="100.00")]
    accepted = data(preview(client, fresh))["review"]
    assert record(client, [row(a, amount="200.00")], accepted).status_code == 409


def test_retry_replays_once_and_cross_tool_operation_collision_is_refused(house):
    _, client, a, b = house
    rows = [row(a)]
    accepted = data(preview(client, rows))["review"]
    op = uuid.uuid4()
    assert record(client, rows, accepted, op).status_code == 201
    assert record(client, rows, accepted, op).status_code == 200
    assert record(client, [row(b)], operation=op).status_code == 400
    response = client.post(
        "/api/v1/billing/payments/history/",
        {
            "tenant": str(b.tenant.public_id),
            "rows": [row(b)],
            "operation_id": str(op),
        },
        format="json",
    )
    assert response.status_code == 400
    assert Payment.objects.count() == 1


def test_scope_checks_preview_record_and_replay(house):
    org, client, a, _ = house
    rows = [row(a)]
    accepted = data(preview(client, rows))["review"]
    op = uuid.uuid4()
    assert record(client, rows, accepted, op).status_code == 201
    unassigned = member_client(org, "manager", "bulk-unassigned")
    other = member_client(Organization.objects.create(name="Other"), "landlord", "bulk-other")
    for outsider in (unassigned, other):
        result = preview(outsider, rows)
        assert result.status_code in (200, 403)
        if result.status_code == 200:
            assert not data(result)["ok"] and a.tenant.full_name not in str(data(result))
        assert record(outsider, rows, accepted, op).status_code in (400, 403, 409)
    assert record(unassigned, rows, accepted, op).status_code == 403
    assert APIClient().post(BASE + "preview/", {"rows": rows}, format="json").status_code in (
        401,
        403,
    )
    tenant_client = member_client(org, "tenant", "bulk-tenant")
    assert preview(tenant_client, rows).status_code == 403


def test_pending_online_paid_early_end_and_billed_from_are_refused(house):
    _, client, a, b = house
    pending_collection(bill(a, LAST_MONTH), a.organization)
    assert "being confirmed" in data(preview(client, [row(a)]))["rows"][0]["error"]
    invoice = bill(b, LAST_MONTH)
    record_payment(
        invoice=invoice, amount=b.monthly_rent, method="cash", paid_on=timezone.localdate()
    )
    assert "fully paid" in data(preview(client, [row(b)]))["rows"][0]["error"]
    Lease.objects.filter(pk=b.pk).update(billed_from=THIS_MONTH)
    assert "before billing" in data(preview(client, [row(b)]))["rows"][0]["error"]
    Lease.objects.filter(pk=b.pk).update(status="ended", ended_at=timezone.now().replace(day=1))
    assert not data(preview(client, [row(b, month=f"{add_months(THIS_MONTH, 1):%Y-%m}")]))["ok"]


def test_bounds_and_required_record_fields(house):
    _, client, a, _ = house
    for rows in ([], [row(a)] * 101):
        assert preview(client, rows).status_code == 400
    assert client.post(BASE + "record/", {"rows": [row(a)]}, format="json").status_code == 400


def test_preview_reads_are_constant_for_one_and_fifty_rows(house):
    org, client, a, _ = house
    with CaptureQueriesContext(connection) as small:
        assert data(preview(client, [row(a)]))["ok"]
    rows = [row(a, nrc="", phone=a.tenant.phone_number)]
    for n in range(49):
        lease = make_lease(org, unit_name=f"Room {n}", phone=f"+260975{n:06d}", rent="1000")
        rows.append(row(lease, nrc="", phone=lease.tenant.phone_number))
    with CaptureQueriesContext(connection) as large:
        assert data(preview(client, rows))["ok"]
    assert len(large) == len(small), (len(small), len(large))


def test_bulk_file_accepts_nrc_phone_and_checks_headers_cells_and_limits(house):
    _, client, _, _ = house

    def upload(text):
        return client.post(
            BASE + "file/",
            {
                "file": SimpleUploadedFile("rent.csv", text.encode(), content_type="text/csv"),
            },
            format="multipart",
        )

    text = (
        "NRC,Phone,Property,Unit,Month,Amount,Date paid,Method\n"
        "123456/10/1,,,,Jan 2026,100,05/01/2026,Cash\n"
    )
    result = data(upload(text))["rows"][0]
    assert result["nrc"] == "123456/10/1" and result["phone"] == "" and result["month"] == "2026-01"
    assert not Payment.objects.exists()
    for bad in (
        text.replace("NRC,Phone,", "Tenant,Name,"),
        text.replace("NRC,Phone,", "NRC,NRC,"),
        text + "x" * 2001,
        text + (text.splitlines()[1] + "\n") * 101,
    ):
        assert upload(bad).status_code == 400
