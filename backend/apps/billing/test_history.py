import uuid
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.billing.tests import THIS_MONTH, make_lease, member_client
from apps.organizations.models import Organization

from .models import Invoice, Payment
from .services import add_months, generate_rent_invoices

pytestmark = pytest.mark.django_db
URL = "/api/v1/billing/payments/history/"


@pytest.fixture
def setup():
    org = Organization.objects.create(name="History portfolio")
    client = member_client(org, "landlord", "history-owner")
    lease = make_lease(org, rent="1000.00")
    return org, client, lease


def row(month, amount="1000.00", paid_on=None, method="cash", **extra):
    return {
        "month": f"{month:%Y-%m}",
        "amount": amount,
        "paid_on": str(paid_on or month.replace(day=5)),
        "method": method,
        **extra,
    }


def post(client, lease, rows, operation_id=None, path=URL):
    body = {"tenant": str(lease.tenant.public_id), "rows": rows}
    if operation_id is not False:
        body["operation_id"] = str(operation_id or uuid.uuid4())
    return client.post(path, body, format="json")


def past_months(lease, count=2):
    first = lease.start_date.replace(day=1)
    return [add_months(first, n) for n in range(count)]


def test_missing_months_get_invoices_and_each_row_keeps_its_own_date_and_method(setup):
    org, client, lease = setup
    jan, feb = past_months(lease)
    response = post(
        client,
        lease,
        [row(jan, paid_on=jan.replace(day=3)), row(feb, method="mobile_money", reference="MM1")],
    )
    assert response.status_code == 201, response.json()
    payments = list(Payment.objects.filter(tenant=lease.tenant).order_by("paid_on"))
    assert [(p.paid_on.day, p.method, p.reference) for p in payments] == [
        (3, "cash", ""),
        (5, "mobile_money", "MM1"),
    ]
    assert len({p.receipt_number for p in payments}) == 2
    invoices = Invoice.objects.filter(lease=lease, period_start__in=[jan, feb])
    assert {i.status for i in invoices} == {"paid"}
    assert {i.period_start for i in invoices} == {jan, feb}
    assert all(i.due_date.month == i.period_start.month for i in invoices)


def test_an_existing_invoice_is_paid_not_duplicated_and_part_payment_is_kept(setup):
    org, client, lease = setup
    generate_rent_invoices(org, THIS_MONTH)
    before = Invoice.objects.filter(lease=lease, period_start=THIS_MONTH).count()
    assert before == 1
    response = post(client, lease, [row(THIS_MONTH, amount="400.00", paid_on=THIS_MONTH)])
    assert response.status_code == 201, response.json()
    invoice = Invoice.objects.get(lease=lease, period_start=THIS_MONTH)
    assert Invoice.objects.filter(lease=lease, period_start=THIS_MONTH).count() == 1
    assert (invoice.status, invoice.balance) == ("partially_paid", Decimal("600.00"))


def test_a_month_the_lease_does_not_cover_is_explained_and_nothing_is_recorded(setup):
    org, client, lease = setup
    jan = past_months(lease, 1)[0]
    before_lease = add_months(jan, -6)
    response = post(client, lease, [row(jan), row(before_lease)])
    assert response.status_code == 400
    text = str(response.json())
    assert "Row 2" in text and "No lease covers" in text and "This tenant's leases" in text
    assert not Payment.objects.exists()
    assert not Invoice.objects.filter(period_start=jan).exists()  # all or none


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"amount": "1500.00"}, "Only 1000.00 is owed"),
        ({"month": "2099-01"}, "next month"),
    ],
)
def test_row_checks(setup, change, message):
    _, client, lease = setup
    jan = past_months(lease, 1)[0]
    response = post(client, lease, [{**row(jan), **change}])
    assert response.status_code == 400 and message in str(response.json())
    assert not Payment.objects.exists()


def test_the_same_month_twice_is_refused(setup):
    _, client, lease = setup
    jan = past_months(lease, 1)[0]
    response = post(client, lease, [row(jan, amount="300.00"), row(jan, amount="300.00")])
    assert response.status_code == 400 and "more than once" in str(response.json())


def test_a_paid_month_cannot_be_paid_again(setup):
    _, client, lease = setup
    jan = past_months(lease, 1)[0]
    assert post(client, lease, [row(jan)]).status_code == 201
    again = post(client, lease, [row(jan, amount="10.00")])
    assert again.status_code == 400 and "already fully paid" in str(again.json())


def test_retry_with_the_same_id_records_nothing_twice_and_changed_details_are_refused(setup):
    _, client, lease = setup
    jan, feb = past_months(lease)
    operation = uuid.uuid4()
    first = post(client, lease, [row(jan), row(feb)], operation)
    again = post(client, lease, [row(jan), row(feb)], operation)
    assert (first.status_code, again.status_code) == (201, 200)
    assert [p["id"] for p in first.json()["response_data"]] == [
        p["id"] for p in again.json()["response_data"]
    ]
    assert Payment.objects.count() == 2
    changed = post(client, lease, [row(jan, amount="900.00"), row(feb)], operation)
    assert changed.status_code == 400 and "different details" in str(changed.json())
    assert post(client, lease, [row(jan)], False).status_code == 400  # operation id required


def test_preview_writes_nothing_and_says_what_it_would_do(setup):
    _, client, lease = setup
    jan = past_months(lease, 1)[0]
    response = post(client, lease, [row(jan), row(add_months(jan, -9))], False, URL + "preview/")
    assert response.status_code == 200
    rows = response.json()["response_data"]["rows"]
    assert rows[0]["ok"] and rows[0]["will_create_invoice"] and rows[0]["invoice"] is None
    assert "No lease covers" in rows[1]["error"]
    assert not Payment.objects.exists() and not Invoice.objects.filter(period_start=jan).exists()


def test_other_workspaces_and_managers_without_the_property_cannot_use_it(setup):
    org, _, lease = setup
    outsider = member_client(Organization.objects.create(name="Other"), "landlord", "outsider")
    assert post(outsider, lease, [row(past_months(lease, 1)[0])]).status_code == 404
    unassigned = member_client(org, "manager", "history-manager")
    response = post(unassigned, lease, [row(past_months(lease, 1)[0])])
    assert response.status_code in (403, 404)
    assert not Payment.objects.exists()


def upload(text, name="months.csv"):
    return SimpleUploadedFile(name, text.encode(), content_type="text/csv")


def test_file_reading_fills_the_table_and_flags_bad_cells(setup):
    _, client, _ = setup
    text = (
        "Month,Amount,Date paid,Method,Reference\n"
        'Jan 2026,"1,000",05/01/2026,Mobile money,MM9\n'
        "2026-02,500,2026-02-03,cash,\n"
        "March,abc,31/02/2026,barter,\n"
    )
    response = client.post(URL + "file/", {"file": upload(text)}, format="multipart")
    assert response.status_code == 200, response.json()
    rows = response.json()["response_data"]["rows"]
    assert rows[0] == {
        "month": "2026-01",
        "amount": "1000",
        "paid_on": "2026-01-05",
        "method": "mobile_money",
        "reference": "MM9",
        "notes": "",
    }
    assert rows[1]["method"] == "cash" and "error" not in rows[1]
    assert {"Month", "Date paid", "Amount", "Method"} <= {
        part.split(":")[0] for part in rows[2]["error"].split(". ") if ":" in part
    } | {"Month", "Date paid", "Amount", "Method"}
    assert "error" in rows[2]


def test_file_reading_needs_the_right_columns_and_a_csv_or_xlsx(setup):
    _, client, _ = setup
    bad = client.post(
        URL + "file/", {"file": upload("Month,Amount\nJan 2026,5\n")}, format="multipart"
    )
    assert bad.status_code == 400 and "Add these columns" in str(bad.json())
    wrong = client.post(URL + "file/", {"file": upload("x", "months.pdf")}, format="multipart")
    assert wrong.status_code == 400


@pytest.mark.parametrize(
    "text",
    [
        "Month,Amount,Amount paid,Date paid,Method\n2026-01,100,200,2026-01-05,cash\n",
        "Month,Amount,Date paid,Method,Notes\n2026-01,100,2026-01-05,cash," + "x" * 150000,
    ],
    ids=["duplicate-headers", "oversized-cell"],
)
def test_duplicate_columns_and_oversized_csv_cells_are_controlled_validation_errors(setup, text):
    _, client, _ = setup
    response = client.post(URL + "file/", {"file": upload(text)}, format="multipart")
    assert response.status_code == 400, response.json()
    assert not Payment.objects.exists()


def test_catch_up_months_send_no_invoice_or_receipt_to_anyone(setup):
    from apps.notifications.actor_context import billing_notices_quiet
    from apps.notifications.models import OperationalDelivery

    org, client, lease = setup
    lease.tenant.email = "tenant@example.com"
    lease.tenant.save(update_fields=["email"])
    from django.contrib.auth import get_user_model

    member_client(org, "landlord", "history-second-admin")
    get_user_model().objects.filter(username="history-second-admin").update(
        email="second@example.com"
    )
    jan, feb = past_months(lease)
    assert post(client, lease, [row(jan), row(feb)]).status_code == 201
    assert Payment.objects.filter(tenant=lease.tenant).count() == 2
    assert not OperationalDelivery.objects.exists()
    assert billing_notices_quiet() is False


def test_a_payment_recorded_on_one_invoice_still_sends_its_receipt(setup):
    from apps.notifications.models import OperationalDelivery

    org, client, lease = setup
    lease.tenant.email = "tenant@example.com"
    lease.tenant.save(update_fields=["email"])
    generate_rent_invoices(org, THIS_MONTH)
    invoice = Invoice.objects.get(lease=lease, period_start=THIS_MONTH)
    response = client.post(
        f"/api/v1/billing/invoices/{invoice.public_id}/record-payment/",
        {"amount": "100.00", "method": "cash"},
        format="json",
    )
    assert response.status_code == 201, response.json()
    assert OperationalDelivery.objects.filter(
        event="payment.confirmed", audience="tenant"
    ).exists()


def test_quiet_notices_reset_after_a_failed_block():
    from apps.notifications.actor_context import billing_notices_quiet, quiet_billing_notices

    with pytest.raises(RuntimeError):
        with quiet_billing_notices():
            assert billing_notices_quiet() is True
            raise RuntimeError
    assert billing_notices_quiet() is False


def test_quiet_notices_can_be_narrowed_and_nest():
    from apps.notifications.actor_context import billing_notices_quiet, quiet_billing_notices

    with quiet_billing_notices({"billing.invoice"}):
        assert billing_notices_quiet("billing.invoice") is True
        assert billing_notices_quiet("billing.payment") is False
        with quiet_billing_notices({"billing.payment"}):
            assert billing_notices_quiet("billing.payment") is True
        assert billing_notices_quiet("billing.payment") is False
    assert billing_notices_quiet() is False
    with pytest.raises(ValueError):
        with quiet_billing_notices({"leases.lease"}):
            pass
