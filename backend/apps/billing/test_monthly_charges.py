from decimal import Decimal
from uuid import uuid4

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.organizations.models import Organization, PropertyAssignment

from .models import Invoice, MonthlyCharge, Payment
from .services import add_months, generate_rent_invoices, record_tenant_payment
from .tests import THIS_MONTH, make_lease, member_client

pytestmark = pytest.mark.django_db
URL = "/api/v1/billing/monthly-charges/"


@pytest.fixture
def charges():
    org = Organization.objects.create(name="Boarding house")
    client = member_client(org, "landlord", "monthly-owner")
    lease = make_lease(org, rent="1000.00")
    return org, client, lease


def body(lease, **changes):
    return {
        "lease": str(lease.public_id),
        "name": "Water",
        "kind": "utility",
        "amount": "100.00",
        "start_month": str(THIS_MONTH),
        **changes,
    }


def create(client, lease, **changes):
    response = client.post(URL, body(lease, **changes), format="json")
    assert response.status_code == 201, response.data
    return MonthlyCharge.objects.get(public_id=response.data["id"])


def test_generation_uses_separate_lines_partial_payment_and_deposit_stays_separate(charges):
    org, client, lease = charges
    charge = create(client, lease)
    generate_rent_invoices(org, THIS_MONTH)
    invoice = Invoice.objects.get(lease=lease, period_start=THIS_MONTH)
    assert invoice.total == Decimal("1100.00")
    assert list(invoice.lines.order_by("pk").values_list("kind", "amount")) == [
        ("rent", Decimal("1000")),
        ("utility", Decimal("100")),
    ]
    assert invoice.lines.get(monthly_charge=charge).description == "Water"
    record_tenant_payment(
        tenant=lease.tenant,
        amount=Decimal("1000"),
        method="cash",
        paid_on=THIS_MONTH,
        invoices=Invoice.objects.filter(pk=invoice.pk),
        leases=lease.__class__.objects.filter(pk=lease.pk),
        operation_id=uuid4(),
    )
    invoice.refresh_from_db()
    assert invoice.balance == Decimal("100")
    assert invoice.status == "partially_paid"
    assert not invoice.lines.filter(kind="deposit").exists()


def test_used_charge_changes_create_future_version_and_leave_invoice_intact(charges):
    org, client, lease = charges
    charge = create(client, lease)
    generate_rent_invoices(org, THIS_MONTH)
    url = f"{URL}{charge.public_id}/"
    assert client.patch(url, {"amount": "150"}, format="json").status_code == 400
    next_month = add_months(THIS_MONTH, 1)
    changed = client.patch(url, {"amount": "150", "start_month": str(next_month)}, format="json")
    assert changed.status_code == 200, changed.data
    assert changed.data["id"] != str(charge.public_id)
    charge.refresh_from_db()
    assert charge.end_month == THIS_MONTH and charge.amount == Decimal("100")
    assert Invoice.objects.get(lease=lease).total == Decimal("1100")
    assert client.delete(url).status_code == 400
    generate_rent_invoices(org, next_month)
    assert Invoice.objects.get(lease=lease, period_start=next_month).total == Decimal("1150")


def test_history_requires_review_of_extras_and_rejects_stale_schedule(charges):
    _, client, lease = charges
    charge = create(client, lease)
    payload = {
        "tenant": str(lease.tenant.public_id),
        "operation_id": str(uuid4()),
        "rows": [
            {
                "month": THIS_MONTH.strftime("%Y-%m"),
                "amount": "1000",
                "paid_on": str(THIS_MONTH),
                "method": "cash",
            }
        ],
    }
    preview = client.post("/api/v1/billing/payments/history/preview/", payload, format="json")
    assert preview.status_code == 200, preview.data
    assert preview.data["rows"][0]["balance"] == Decimal("1100")
    charge.amount = Decimal("150")
    charge.save()
    payload["review"] = preview.data["review"]
    result = client.post("/api/v1/billing/payments/history/", payload, format="json")
    assert result.status_code == 400 and "review" in str(result.data)
    assert not Payment.objects.exists()
    fresh = client.post("/api/v1/billing/payments/history/preview/", payload, format="json")
    payload["review"] = fresh.data["review"]
    assert (
        client.post("/api/v1/billing/payments/history/", payload, format="json").status_code == 201
    )
    assert Invoice.objects.get(lease=lease).balance == Decimal("150")
    assert (
        client.post("/api/v1/billing/payments/history/", payload, format="json").status_code == 200
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"amount": "0"},
        {"amount": "-1"},
        {"amount": "1.001"},
        {"kind": "deposit"},
        {"start_month": str(THIS_MONTH.replace(day=2))},
        {"end_month": "2099-01-01"},
        {"amount": "9999999999.99"},
        {"name": ""},
    ],
)
def test_invalid_monthly_changes_are_rejected(charges, changes):
    _, client, lease = charges
    response = client.post(URL, body(lease, **changes), format="json")
    assert response.status_code == 400, response.data
    assert not MonthlyCharge.objects.exists()


def test_restarting_a_billed_charge_preserves_the_existing_gap(charges):
    org, client, lease = charges
    charge = create(client, lease, end_month=str(THIS_MONTH))
    generate_rent_invoices(org, THIS_MONTH)
    restart = add_months(THIS_MONTH, 2)
    response = client.patch(
        f"{URL}{charge.public_id}/",
        {
            "amount": "125",
            "start_month": str(restart),
            "end_month": None,
        },
        format="json",
    )
    assert response.status_code == 200, response.data
    charge.refresh_from_db()
    assert charge.end_month == THIS_MONTH
    gap = add_months(THIS_MONTH, 1)
    generate_rent_invoices(org, gap)
    assert Invoice.objects.get(lease=lease, period_start=gap).total == Decimal("1000")
    generate_rent_invoices(org, restart)
    assert Invoice.objects.get(lease=lease, period_start=restart).total == Decimal("1125")


def test_scoped_managers_and_other_workspaces_cannot_read_or_write(charges):
    org, client, lease = charges
    charge = create(client, lease)
    manager = member_client(org, "manager", "monthly-manager")
    url = f"{URL}{charge.public_id}/"
    assert manager.get(url).status_code == 404
    assert manager.post(URL, body(lease, name="Power"), format="json").status_code == 400
    membership = org.memberships.get(user__username="monthly-manager")
    PropertyAssignment.objects.create(
        organization=org, membership=membership, property=lease.unit.property
    )
    assert manager.get(url).status_code == 200
    assert manager.post(URL, body(lease, name="Power"), format="json").status_code == 201
    stranger_org = Organization.objects.create(name="Other")
    stranger = member_client(stranger_org, "landlord", "monthly-stranger")
    assert stranger.get(url).status_code == 404
    assert stranger.patch(url, {"amount": "1"}, format="json").status_code == 404
    assert APIClient().get(URL).status_code in (401, 403)


def test_defaults_copy_on_creation_and_do_not_change_existing_lease(charges):
    org, _, lease = charges
    prop = lease.unit.property
    prop.monthly_charge_defaults = [{"name": "Water", "amount": "75.00", "kind": "utility"}]
    prop.save()
    fresh = make_lease(org, unit_name="Second", phone="+260971111111", rent="1200")
    assert fresh.monthly_charges.get().amount == Decimal("75")
    assert not lease.monthly_charges.exists()
    prop.monthly_charge_defaults[0]["amount"] = "300.00"
    prop.save()
    assert fresh.monthly_charges.get().amount == Decimal("75")


def test_advance_review_shows_monthly_extras_and_rejects_stale_amounts(charges):
    org, client, lease = charges
    charge = create(client, lease)
    generate_rent_invoices(org, THIS_MONTH)
    request = {"tenant": str(lease.tenant.public_id), "amount": "3000"}
    preview = client.post("/api/v1/billing/payments/plan/", request, format="json")
    assert preview.status_code == 200, preview.data
    assert preview.data["surplus"] == Decimal("1900")
    rows = preview.data["advance_rows"]
    assert len(rows) == 2
    assert [(r["total"], r["applied"], r["balance_after"]) for r in rows] == [
        (Decimal("1100"), Decimal("1100"), Decimal(0)),
        (Decimal("1100"), Decimal("800"), Decimal("300")),
    ]
    payload = {
        **request,
        "advance": True,
        "advance_review": preview.data["advance_review"],
        "operation_id": str(uuid4()),
        "method": "cash",
        "paid_on": str(THIS_MONTH),
    }
    next_month = add_months(THIS_MONTH, 1)
    changed = client.patch(
        f"{URL}{charge.public_id}/",
        {"amount": "150", "start_month": str(next_month)},
        format="json",
    )
    assert changed.status_code == 200, changed.data
    refused = client.post("/api/v1/billing/payments/record/", payload, format="json")
    assert refused.status_code == 400 and "advance_review" in str(refused.data)
    assert not Payment.objects.exists()
    fresh = client.post("/api/v1/billing/payments/plan/", request, format="json")
    payload["advance_review"] = fresh.data["advance_review"]
    recorded = client.post("/api/v1/billing/payments/record/", payload, format="json")
    assert recorded.status_code == 201, recorded.data
    assert sum(Payment.objects.values_list("amount", flat=True)) == Decimal("3000")
    assert Invoice.objects.get(
        lease=lease, period_start=add_months(THIS_MONTH, 2)
    ).balance == Decimal("400")


def test_checklist_preview_includes_extras_and_detects_a_stale_charge(charges):
    _, client, lease = charges
    charge = create(client, lease)
    root = "/api/v1/billing/payments/month/"
    sheet = client.get(
        root,
        {"property": str(lease.unit.property.public_id), "month": THIS_MONTH.strftime("%Y-%m")},
    )
    assert sheet.status_code == 200, sheet.data
    sheet_row = sheet.data["rows"][0]
    request = {
        "property": str(lease.unit.property.public_id),
        "month": THIS_MONTH.strftime("%Y-%m"),
        "rows": [
            {
                "row": sheet_row["row"],
                "amount": "1100",
                "paid_on": str(THIS_MONTH),
                "method": "cash",
            }
        ],
        "send_receipts": False,
    }
    preview = client.post(root + "preview/", request, format="json")
    assert preview.status_code == 200 and preview.data["ok"], preview.data
    assert preview.data["new_invoices"][0]["total"] == Decimal("1100")
    charge.amount = Decimal("125")
    charge.save()
    recorded = client.post(
        root + "record/",
        {**request, "review": preview.data["review"], "operation_id": str(uuid4())},
        format="json",
    )
    assert recorded.status_code == 409
    assert not Payment.objects.exists()


def test_list_query_count_does_not_grow_per_charge(charges):
    _, client, lease = charges
    create(client, lease)
    with CaptureQueriesContext(connection) as small:
        assert client.get(URL, {"page_size": 1}).status_code == 200
    MonthlyCharge.objects.bulk_create(
        [
            MonthlyCharge(
                organization=lease.organization,
                lease=lease,
                name=f"History {i}",
                kind="utility",
                amount=10,
                start_month=THIS_MONTH,
            )
            for i in range(49)
        ]
    )
    with CaptureQueriesContext(connection) as full:
        response = client.get(URL, {"page_size": 50})
    assert response.status_code == 200
    assert len(response.json()["response_data"]) == 50
    assert len(full) == len(small)


def bill_and_void(org, client, lease):
    generate_rent_invoices(org, THIS_MONTH)
    invoice = Invoice.objects.exclude(status="void").get(lease=lease)
    url = f"/api/v1/billing/invoices/{invoice.public_id}/void/"
    assert client.post(url, {}, format="json").status_code == 200
    return invoice


def can_remove(client, lease):
    rows = client.get(f"{URL}?lease={lease.public_id}").data["results"]
    return [row["can_remove"] for row in rows]


def test_wrong_charge_is_corrected_for_the_same_month_after_voiding(charges):
    org, client, lease = charges
    charge = create(client, lease, amount="500.00")
    voided = bill_and_void(org, client, lease)
    fixed = client.patch(f"{URL}{charge.public_id}/", {"amount": "50.00"}, format="json")
    assert fixed.status_code == 200, fixed.data
    assert fixed.data["id"] == str(charge.public_id)
    generate_rent_invoices(org, THIS_MONTH)
    live = Invoice.objects.exclude(status="void").get(lease=lease)
    assert live.total == Decimal("1050.00")
    voided.refresh_from_db()
    assert voided.total == Decimal("1500.00")
    assert voided.lines.get(kind="utility").amount == Decimal("500.00")
    # Billed again, so the same month is protected once more.
    again = client.patch(f"{URL}{charge.public_id}/", {"amount": "60.00"}, format="json")
    assert again.status_code == 400


def test_charge_is_removable_only_while_no_live_invoice_uses_it(charges):
    org, client, lease = charges
    charge = create(client, lease)
    assert can_remove(client, lease) == [True]
    generate_rent_invoices(org, THIS_MONTH)
    assert can_remove(client, lease) == [False]
    assert client.delete(f"{URL}{charge.public_id}/").status_code == 400
    invoice = Invoice.objects.get(lease=lease)
    client.post(f"/api/v1/billing/invoices/{invoice.public_id}/void/", {}, format="json")
    assert can_remove(client, lease) == [True]
    assert client.delete(f"{URL}{charge.public_id}/").status_code == 204
    line = invoice.lines.get(kind="utility")
    assert (line.description, line.amount) == ("Water", Decimal("100.00"))


def test_past_month_charge_can_be_corrected_but_not_moved_earlier(charges):
    org, client, lease = charges
    charge = create(client, lease)
    last = add_months(THIS_MONTH, -1)
    MonthlyCharge.objects.filter(pk=charge.pk).update(start_month=last)
    url = f"{URL}{charge.public_id}/"
    earlier = str(add_months(last, -1))
    assert client.patch(url, {"start_month": earlier}, format="json").status_code == 400
    assert client.patch(url, {"amount": "80"}, format="json").status_code == 200
    generate_rent_invoices(org, last)
    assert Invoice.objects.get(lease=lease).total == Decimal("1080")


def new_lease(client, lease, **changes):
    from apps.properties.models import Unit

    unit = Unit.objects.create(
        organization=lease.organization, property=lease.unit.property, name="New", rent_amount=1000
    )
    return client.post(
        "/api/v1/leases/",
        {
            "tenant": str(lease.tenant.public_id),
            "unit": str(unit.public_id),
            "start_date": str(add_months(THIS_MONTH, -6)),
            "end_date": str(add_months(THIS_MONTH, 6)),
            "monthly_rent": "1000.00",
            "monthly_charges": [{"name": "Water", "amount": "150.00"}],
            **changes,
        },
        format="json",
    )


def test_running_lease_extras_start_this_month_unless_chosen(charges):
    _, client, lease = charges
    made = new_lease(client, lease)
    assert made.status_code == 201, made.data
    charge = MonthlyCharge.objects.get(lease__public_id=made.data["id"])
    assert charge.start_month == THIS_MONTH


def test_extras_start_month_is_chosen_and_validated(charges):
    _, client, lease = charges
    for wrong in (add_months(THIS_MONTH, -7), add_months(THIS_MONTH, 8), THIS_MONTH.replace(day=2)):
        made = new_lease(client, lease, monthly_charges_from=str(wrong))
        assert made.status_code == 400 and "monthly_charges_from" in str(made.data)
        lease.unit.property.units.filter(name="New").delete()
    chosen = add_months(THIS_MONTH, -6)
    made = new_lease(client, lease, monthly_charges_from=str(chosen))
    assert made.status_code == 201, made.data
    assert MonthlyCharge.objects.get(lease__public_id=made.data["id"]).start_month == chosen
