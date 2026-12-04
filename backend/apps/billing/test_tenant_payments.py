# ruff: noqa: F811  (fixtures are imported from .tests)
"""One payment recorded for a tenant and spread over their open invoices."""

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.organizations.models import Organization, OrganizationMembership, PropertyAssignment
from apps.payments.models import Collection, Destination

from .models import Invoice, InvoiceLine, Payment
from .services import create_invoice, record_payment
from .tests import (  # noqa: F401
    THIS_MONTH,
    User,
    make_lease,
    manager,
    member_client,
    org,
)

URL = "/api/v1/billing/payments/record/"
INVOICES = "/api/v1/billing/invoices/"
TODAY = timezone.localdate()


def month(back):
    """First of the month `back` months ago; negative counts forward."""
    index = THIS_MONTH.year * 12 + THIS_MONTH.month - 1 - back
    return THIS_MONTH.replace(year=index // 12, month=index % 12 + 1, day=1)


def bill(lease, back, amount="1000.00", **extra):
    start = month(back)
    return create_invoice(
        organization=lease.organization,
        tenant=lease.tenant,
        lease=lease,
        period_start=start,
        issue_date=start,
        due_date=extra.pop("due_date", start),
        lines=[
            {"kind": InvoiceLine.Kind.RENT, "description": f"Rent {start:%B %Y}", "amount": amount}
        ],
    )


@pytest.fixture
def lease(org):
    return make_lease(org)


def post(client, lease, **fields):
    body = {"tenant": str(lease.tenant.public_id), "amount": "1000.00", "method": "cash", **fields}
    return client.post(URL, body, format="json")


def rows(response):
    return response.json()["response_data"]


@pytest.mark.django_db
def test_amount_fills_the_oldest_invoice_first_and_spills_into_the_next(manager, lease):
    newest, oldest, middle = bill(lease, 0), bill(lease, 2), bill(lease, 1)
    response = post(manager, lease, amount="1500.00", paid_on=str(TODAY), reference="MP1")
    assert response.status_code == 201
    data = rows(response)
    assert [Decimal(row["amount"]) for row in data] == [Decimal("1000.00"), Decimal("500.00")]
    assert [row["invoice_reference"] for row in data] == [oldest.reference, middle.reference]
    assert len({row["receipt_number"] for row in data}) == 2
    for invoice in (oldest, middle, newest):
        invoice.refresh_from_db()
    assert (oldest.status, middle.status, newest.status) == ("paid", "partially_paid", "open")
    assert middle.balance == Decimal("500.00") and newest.balance == Decimal("1000.00")
    assert {row["reference"] for row in data} == {"MP1"}


@pytest.mark.django_db
def test_payment_larger_than_everything_owed_is_refused_and_records_nothing(manager, lease):
    bill(lease, 1)
    bill(lease, 0)
    response = post(manager, lease, amount="2000.01")
    assert response.status_code == 400
    assert "2000.00" in str(response.json()["response_data"]["amount"])
    assert Payment.objects.count() == 0
    assert not Invoice.objects.filter(status="paid").exists()


@pytest.mark.django_db
def test_exactly_everything_owed_settles_every_invoice(manager, lease):
    bill(lease, 1)
    bill(lease, 0)
    assert post(manager, lease, amount="2000.00").status_code == 201
    assert set(Invoice.objects.values_list("status", flat=True)) == {"paid"}


@pytest.mark.django_db
def test_no_open_invoices_is_a_plain_message(manager, lease):
    invoice = bill(lease, 0)
    record_payment(invoice=invoice, amount=Decimal("1000.00"), method="cash", paid_on=TODAY)
    response = post(manager, lease)
    assert response.status_code == 400
    assert "no open invoices" in str(response.json()["response_data"]["amount"]).lower()


@pytest.mark.django_db
def test_void_invoices_are_never_paid(manager, lease):
    voided, live = bill(lease, 1), bill(lease, 0)
    voided.status = Invoice.Status.VOID
    voided.save(update_fields=["status"])
    data = rows(post(manager, lease, amount="1000.00"))
    assert [row["invoice_reference"] for row in data] == [live.reference]


@pytest.mark.django_db
def test_choosing_invoices_limits_where_the_money_can_go(manager, lease):
    older, newer = bill(lease, 1), bill(lease, 0)
    data = rows(post(manager, lease, amount="1000.00", invoices=[str(newer.public_id)]))
    assert [row["invoice_reference"] for row in data] == [newer.reference]
    # The older invoice is the only one allowed, and it owes 1000: more is refused.
    refused = post(manager, lease, amount="1500.00", invoices=[str(older.public_id)])
    assert refused.status_code == 400
    older.refresh_from_db()
    assert older.balance == Decimal("1000.00")


@pytest.mark.django_db
def test_a_pending_online_payment_keeps_its_invoice_out_of_reach(manager, lease, org):
    pending, other = bill(lease, 1), bill(lease, 0)
    destination = Destination.objects.create(
        organization=org,
        phone="+260971234567",
        operator="mtn",
        account_name="Receiving",
        approved_by=User.objects.first(),
        approval_reason="Fixture",
    )
    Collection.objects.create(
        organization=org,
        invoice=pending,
        initiated_by=User.objects.first(),
        destination=destination,
        environment="test",
        idempotency_key=uuid4(),
        amount="1000.00",
        debit_account_id="x",
    )
    # The invoice list tells the drawer which invoice the server will skip.
    listed = manager.get(f"{INVOICES}?tenant={lease.tenant.public_id}&unpaid=true").json()
    body = listed["response_data"]
    flags = {row["reference"]: row["payment_pending"] for row in body}
    assert flags == {pending.reference: True, other.reference: False}
    data = rows(post(manager, lease, amount="1000.00"))
    assert [row["invoice_reference"] for row in data] == [other.reference]


@pytest.mark.django_db
def test_backdating_works_and_the_future_is_refused(manager, lease):
    bill(lease, 0)
    past = str(TODAY - timedelta(days=40))
    assert rows(post(manager, lease, amount="100.00", paid_on=past))[0]["paid_on"] == past
    assert post(manager, lease, amount="100.00", paid_on="2999-01-01").status_code == 400


@pytest.mark.django_db
def test_invalid_amounts_and_unknown_tenants(manager, lease):
    bill(lease, 0)
    for amount in ("0", "-5"):
        assert post(manager, lease, amount=amount).status_code == 400
    ghost = manager.post(
        URL, {"tenant": str(uuid4()), "amount": "10", "method": "cash"}, format="json"
    )
    assert ghost.status_code == 404
    assert Payment.objects.count() == 0


@pytest.mark.django_db
def test_other_workspaces_and_tenants_are_untouchable(manager, lease):
    from apps.organizations.models import Organization

    stranger_org = Organization.objects.create(name="Other Landlord")
    other = make_lease(stranger_org, phone="+260975000111")
    bill(other, 0)
    response = post(manager, other, amount="100.00")
    assert response.status_code == 404
    assert Payment.objects.count() == 0


@pytest.mark.django_db
def test_a_scoped_manager_can_only_pay_invoices_in_their_properties(org, lease):
    bill(lease, 0)
    user_client = member_client(org, OrganizationMembership.Role.MANAGER, "scoped")
    membership = OrganizationMembership.objects.get(user__username="scoped")
    assert post(user_client, lease, amount="100.00").status_code in (403, 404)
    PropertyAssignment.objects.create(
        organization=org, membership=membership, property=lease.unit.property
    )
    assert post(user_client, lease, amount="100.00").status_code == 201


@pytest.mark.django_db
def test_tenants_cannot_use_it(org, lease):
    bill(lease, 0)
    tenant_client = member_client(org, OrganizationMembership.Role.TENANT, "renter")
    assert post(tenant_client, lease, amount="100.00").status_code == 403


@pytest.mark.django_db
def test_queries_stay_flat_from_two_invoices_to_twelve(manager, lease):
    bill(lease, 0)
    bill(lease, 1)
    with CaptureQueriesContext(connection) as small:
        post(manager, lease, amount="1500.00")
    for back in range(2, 14):
        bill(lease, back)
    with CaptureQueriesContext(connection) as large:
        response = post(manager, lease, amount="9000.00")
    assert len(rows(response)) >= 8
    # Each invoice costs a bounded handful of writes; reads must not scale with it.
    per_invoice = (len(large) - len(small)) / (len(rows(response)) - 2)
    assert per_invoice < 25, per_invoice


def advance(client, lease, amount, **fields):
    return post(client, lease, amount=amount, advance=True, **fields)


@pytest.mark.django_db
def test_surplus_is_refused_unless_advance_is_asked_for(manager, lease):
    bill(lease, 0, amount="3900.00")
    refused = post(manager, lease, amount="5000.00")
    assert refused.status_code == 400
    assert Invoice.objects.count() == 1 and Payment.objects.count() == 0


@pytest.mark.django_db
def test_surplus_bills_the_coming_months_and_pays_them(manager, lease):
    current = bill(lease, 0, amount="3900.00")
    response = advance(manager, lease, "9000.00")
    assert response.status_code == 201
    data = rows(response)
    assert [Decimal(row["amount"]) for row in data] == [
        Decimal("3900.00"),
        Decimal("3900.00"),
        Decimal("1200.00"),
    ]
    assert data[0]["invoice_reference"] == current.reference
    new = list(Invoice.objects.exclude(pk=current.pk).order_by("period_start"))
    assert [inv.period_start for inv in new] == [month(-1), month(-2)]
    assert [inv.status for inv in new] == ["paid", "partially_paid"]
    assert new[1].balance == Decimal("2700.00")
    assert all(inv.issue_date == TODAY for inv in new)
    assert len({row["receipt_number"] for row in data}) == 3


@pytest.mark.django_db
def test_exact_fit_creates_no_extra_invoice(manager, lease):
    bill(lease, 0, amount="3900.00")
    assert advance(manager, lease, "3900.00").status_code == 201
    assert Invoice.objects.count() == 1


@pytest.mark.django_db
def test_advance_never_goes_past_the_lease_end(manager, lease):
    bill(lease, 0, amount="3900.00")
    lease.end_date = month(-1).replace(day=28)
    lease.save(update_fields=["end_date"])
    refused = advance(manager, lease, "20000.00")
    assert refused.status_code == 400
    assert "lease ends" in str(refused.json()["response_data"]["amount"]).lower()
    assert Invoice.objects.count() == 1 and Payment.objects.count() == 0
    # Two months are still left on the lease (this one and next): money for them works.
    assert advance(manager, lease, "7800.00").status_code == 201
    assert Invoice.objects.count() == 2


@pytest.mark.django_db
def test_advance_does_not_double_bill_a_month_that_exists(manager, lease):
    bill(lease, 0, amount="3900.00")
    bill(lease, -1, amount="3900.00")
    data = rows(advance(manager, lease, "9000.00"))
    assert Invoice.objects.count() == 3
    assert Invoice.objects.filter(period_start=month(-1)).count() == 1
    assert len(data) == 3


@pytest.mark.django_db
def test_advance_is_capped_at_twelve_months(manager, lease):
    bill(lease, 0, amount="3900.00")
    lease.end_date = month(-40)
    lease.save(update_fields=["end_date"])
    refused = advance(manager, lease, str(Decimal("3900.00") * 14))
    assert refused.status_code == 400
    assert Invoice.objects.count() == 1


@pytest.mark.django_db
def test_advance_with_everything_paid_bills_the_next_month(manager, lease):
    invoice = bill(lease, 0, amount="3900.00")
    record_payment(invoice=invoice, amount=Decimal("3900.00"), method="cash", paid_on=TODAY)
    data = rows(advance(manager, lease, "1000.00"))
    assert len(data) == 1
    assert Invoice.objects.get(period_start=month(-1)).balance == Decimal("2900.00")


@pytest.mark.django_db
def test_advance_refuses_when_the_tenant_has_no_active_lease(manager, lease):
    invoice = bill(lease, 0, amount="3900.00")
    record_payment(invoice=invoice, amount=Decimal("3900.00"), method="cash", paid_on=TODAY)
    lease.status = "ended"
    lease.save(update_fields=["status"])
    refused = advance(manager, lease, "100.00")
    assert refused.status_code == 400
    assert Payment.objects.count() == 1


@pytest.mark.django_db
def test_a_scoped_manager_without_the_property_cannot_bill_ahead(org, lease):
    bill(lease, 0, amount="3900.00")
    client = member_client(org, OrganizationMembership.Role.MANAGER, "outsider")
    assert advance(client, lease, "5000.00").status_code in (403, 404)
    assert Invoice.objects.count() == 1


@pytest.mark.django_db
def test_an_ended_lease_with_unpaid_rent_cannot_be_billed_ahead(manager, lease):
    bill(lease, 0, amount="3900.00")
    lease.status = "ended"
    lease.save(update_fields=["status"])
    refused = advance(manager, lease, "5000.00")
    assert refused.status_code == 400
    assert Payment.objects.count() == 0
    assert Invoice.objects.count() == 1


@pytest.mark.django_db
def test_the_first_advance_payment_can_create_the_first_invoice(manager, lease):
    assert Invoice.objects.count() == 0
    response = advance(manager, lease, "1000.00")
    assert response.status_code == 201
    assert Invoice.objects.get().balance == Decimal("2900.00")


@pytest.mark.django_db
def test_no_invoices_still_404s_without_advance_or_for_a_stranger(manager, lease, org):
    assert post(manager, lease).status_code == 404
    other = member_client(
        Organization.objects.create(name="Elsewhere"), OrganizationMembership.Role.LANDLORD, "far"
    )
    assert advance(other, lease, "1000.00").status_code == 404
    assert Invoice.objects.count() == 0


@pytest.mark.django_db
def test_open_invoices_on_two_leases_ask_to_be_settled_first(manager, lease, org):
    other = make_lease(org, unit_name="9Z", phone="+260974123399")
    bill(lease, 1, amount="500.00")
    bill(other, 0, amount="500.00")
    # Same tenant on two leases is not possible here, so move the second onto them.
    other.tenant.invoices.update(tenant=lease.tenant)
    refused = advance(manager, lease, "5000.00")
    assert refused.status_code == 400
    assert Payment.objects.count() == 0
