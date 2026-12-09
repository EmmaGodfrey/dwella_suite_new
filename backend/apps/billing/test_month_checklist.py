"""Month checklist: one property, one month, many tenants in one save."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.billing.test_tenant_payments import pending_collection
from apps.billing.tests import THIS_MONTH, make_lease, member_client
from apps.leases.models import Lease
from apps.notifications.models import OperationalDelivery
from apps.organizations.models import Organization

from . import checklist
from .models import Invoice, InvoiceLine, Payment
from .services import add_months, create_invoice, record_payment

pytestmark = pytest.mark.django_db
BASE = "/api/v1/billing/payments/month"
LAST_MONTH = add_months(THIS_MONTH, -1)
NEXT = add_months(THIS_MONTH, 1)


@pytest.fixture
def house():
    org = Organization.objects.create(name="Checklist Estates")
    admin = member_client(org, "landlord", "checklist-admin")
    a = make_lease(org, unit_name="2A", phone="+260974000001", rent="1000.00")
    b = make_lease(org, unit_name="2B", phone="+260974000002", rent="1500.00")
    for lease in (a, b):
        lease.tenant.email = f"{lease.unit.name.lower()}@tenants.example.com"
        lease.tenant.save(update_fields=["email"])
    return {"org": org, "admin": admin, "a": a, "b": b, "property": a.unit.property}


def sheet(client, house, month=THIS_MONTH):
    return client.get(
        f"{BASE}/", {"property": str(house["property"].public_id), "month": f"{month:%Y-%m}"}
    )


def rows_of(response):
    assert response.status_code == 200, response.content
    return {row["tenant"]: row for row in response.json()["response_data"]["rows"]}


def line(row_id, amount, paid_on=None, method="cash", reference=""):
    return {
        "row": row_id,
        "amount": str(amount),
        "paid_on": str(paid_on or timezone.localdate()),
        "method": method,
        "reference": reference,
    }


def body(house, rows, month=THIS_MONTH, send=False, **extra):
    return {
        "property": str(house["property"].public_id),
        "month": f"{month:%Y-%m}",
        "send_receipts": send,
        "rows": rows,
        **extra,
    }


def preview(client, house, rows, **kw):
    return client.post(f"{BASE}/preview/", body(house, rows, **kw), format="json")


def record(client, house, rows, review=None, operation_id=None, **kw):
    if review is None:
        response = preview(client, house, rows, **kw)
        assert response.status_code == 200, response.content
        review = response.json()["response_data"]["review"]
    return client.post(
        f"{BASE}/record/",
        body(house, rows, review=review, operation_id=str(operation_id or uuid.uuid4()), **kw),
        format="json",
    )


def row_id(house, tenant, month=THIS_MONTH):
    return rows_of(sheet(house["admin"], house, month))[tenant]["row"]


def bill(lease, month):
    return create_invoice(
        organization=lease.organization,
        tenant=lease.tenant,
        lease=lease,
        period_start=month,
        issue_date=month,
        due_date=month.replace(day=lease.rent_due_day),
        lines=[
            {"kind": InvoiceLine.Kind.RENT, "description": "Rent", "amount": lease.monthly_rent}
        ],
        fiscal=False,
    )


# The sheet ------------------------------------------------------------------------------


def test_sheet_lists_each_tenancy_with_what_is_owed_and_the_next_months(house):
    bill(house["a"], THIS_MONTH)
    found = rows_of(sheet(house["admin"], house))
    assert set(found) == {"Tenant 2A", "Tenant 2B"}
    a, b = found["Tenant 2A"], found["Tenant 2B"]
    assert a["row"].startswith("invoice:") and a["status"] == "not_paid"
    assert b["row"].startswith("lease:") and b["status"] == "not_billed"
    assert Decimal(b["owed"]) == Decimal("1500.00")
    assert [Decimal(m["balance"]) for m in a["ahead"]] == [Decimal("1000.00")] * 3


def test_sheet_query_count_does_not_grow_with_tenancies(house):
    for month in (LAST_MONTH, THIS_MONTH):
        bill(house["a"], month)
    with CaptureQueriesContext(connection) as small:
        sheet(house["admin"], house)
    for n in range(3, 9):
        lease = make_lease(house["org"], unit_name=f"3{n}", phone=f"+26097400010{n}")
        bill(lease, THIS_MONTH)
    with CaptureQueriesContext(connection) as large:
        assert len(rows_of(sheet(house["admin"], house))) == 8
    assert len(large.captured_queries) == len(small.captured_queries)


def test_months_outside_the_lease_and_before_billing_started_show_no_row(house):
    a = house["a"]
    before = add_months(a.start_date.replace(day=1), -1)
    assert "Tenant 2A" not in rows_of(sheet(house["admin"], house, before))
    Lease.objects.filter(pk=a.pk).update(billed_from=THIS_MONTH)
    assert "Tenant 2A" not in rows_of(sheet(house["admin"], house, LAST_MONTH))
    assert "Tenant 2A" in rows_of(sheet(house["admin"], house, THIS_MONTH))


def test_an_ended_lease_shows_for_past_months_only_until_it_ended(house):
    a = house["a"]
    Lease.objects.filter(pk=a.pk).update(
        status=Lease.Status.ENDED, ended_at=timezone.now() - timedelta(days=45)
    )
    ended_month = (timezone.localdate() - timedelta(days=45)).replace(day=1)
    assert "Tenant 2A" in rows_of(sheet(house["admin"], house, ended_month))
    assert "Tenant 2A" not in rows_of(sheet(house["admin"], house, THIS_MONTH))


def renewal_pair(house, *, parent_billed):
    """Lease 2A ends mid last month and is renewed from the next day."""
    a = house["a"]
    mid = LAST_MONTH.replace(day=15)
    Lease.objects.filter(pk=a.pk).update(status=Lease.Status.ENDED, end_date=mid)
    a.refresh_from_db()
    if parent_billed:
        bill(a, LAST_MONTH)
    renewal = Lease.objects.create(
        organization=a.organization,
        reference="LSE-R1",
        tenant=a.tenant,
        unit=a.unit,
        start_date=mid + timedelta(days=1),
        end_date=add_months(THIS_MONTH, 10),
        monthly_rent=a.monthly_rent,
        rent_due_day=a.rent_due_day,
        status=Lease.Status.ACTIVE,
        renewal_of=a,
    )
    return a, renewal


@pytest.mark.parametrize("parent_billed", [True, False])
def test_a_lease_and_its_renewal_are_one_row_for_the_month_they_share(house, parent_billed):
    a, renewal = renewal_pair(house, parent_billed=parent_billed)
    found = [
        r
        for r in sheet(house["admin"], house, LAST_MONTH).json()["response_data"]["rows"]
        if r["tenant"] == "Tenant 2A"
    ]
    assert len(found) == 1
    assert found[0]["lease"] == a.reference
    this = rows_of(sheet(house["admin"], house))["Tenant 2A"]
    assert this["row"] == f"lease:{renewal.public_id}"


def test_two_tenancies_on_one_unit_in_one_month_are_two_rows(house):
    a = house["a"]
    mid = THIS_MONTH.replace(day=10)
    Lease.objects.filter(pk=a.pk).update(status=Lease.Status.ENDED, end_date=mid)
    newcomer = make_lease(house["org"], unit_name="9Z", phone="+260974000099", rent="800.00")
    Lease.objects.filter(pk=newcomer.pk).update(unit=a.unit, start_date=mid + timedelta(days=5))
    tenants = [r["unit"] for r in sheet(house["admin"], house).json()["response_data"]["rows"]]
    assert tenants.count("2A") == 2


# Recording ------------------------------------------------------------------------------


def test_several_tenants_recorded_in_one_save_with_one_receipt_each(house):
    a_row, b_row = row_id(house, "Tenant 2A"), row_id(house, "Tenant 2B")
    response = record(house["admin"], house, [line(a_row, "1000.00"), line(b_row, "700.00")])
    assert response.status_code == 201, response.content
    assert Payment.objects.count() == 2
    inv_a = Invoice.objects.get(lease=house["a"], period_start=THIS_MONTH)
    inv_b = Invoice.objects.get(lease=house["b"], period_start=THIS_MONTH)
    assert inv_a.status == Invoice.Status.PAID
    assert inv_b.status == Invoice.Status.PARTIALLY_PAID and inv_b.balance == Decimal("800.00")


def test_receipts_off_sends_nothing_and_on_sends_receipts_but_never_invoices(house):
    a_row, b_row = row_id(house, "Tenant 2A"), row_id(house, "Tenant 2B")
    assert record(house["admin"], house, [line(a_row, "1000.00")]).status_code == 201
    assert not OperationalDelivery.objects.exists()
    assert record(house["admin"], house, [line(b_row, "1500.00")], send=True).status_code == 201
    events = set(OperationalDelivery.objects.values_list("event", "audience"))
    assert ("payment.confirmed", "tenant") in events
    assert not any(event == "invoice.issued" for event, _ in events)


def test_receipts_can_only_be_sent_for_the_current_month(house):
    a_row = row_id(house, "Tenant 2A", LAST_MONTH)
    response = preview(house["admin"], house, [line(a_row, "1000.00")], month=LAST_MONTH, send=True)
    assert response.status_code == 400
    assert "send_receipts" in str(response.content)


def test_preview_lists_new_invoices_and_the_receipts_it_would_send(house):
    a_row = row_id(house, "Tenant 2A")
    response = preview(house["admin"], house, [line(a_row, "3000.00")], send=True)
    data = response.json()["response_data"]
    assert data["ok"] and not data["errors"]
    assert [n["month"] for n in data["new_invoices"]] == [
        f"{m:%Y-%m-%d}" for m in (THIS_MONTH, NEXT, add_months(THIS_MONTH, 2))
    ]
    assert data["receipts"] == data["receipts_to_send"] == 3
    assert not Invoice.objects.exists() and not Payment.objects.exists()


# Advance --------------------------------------------------------------------------------


def test_advance_skips_paid_months_and_fills_holes_without_duplicates(house):
    a = house["a"]
    current = bill(a, THIS_MONTH)
    record_payment(invoice=current, amount=Decimal("400.00"), method="cash", paid_on=THIS_MONTH)
    paid_next = bill(a, NEXT)
    record_payment(invoice=paid_next, amount=Decimal("1000.00"), method="cash", paid_on=THIS_MONTH)
    later = bill(a, add_months(THIS_MONTH, 3))  # month +2 is a hole before it
    a_row = row_id(house, "Tenant 2A")
    # 600 left this month, +1 paid (skipped), +2 missing (1000), +3 billed (1000) -> 2600.
    data = preview(house["admin"], house, [line(a_row, "2600.00")]).json()["response_data"]
    months = [a_["month"] for a_ in data["rows"][0]["allocations"]]
    assert months == [
        f"{m:%Y-%m-%d}" for m in (THIS_MONTH, add_months(THIS_MONTH, 2), add_months(THIS_MONTH, 3))
    ]
    assert record(house["admin"], house, [line(a_row, "2600.00")]).status_code == 201
    assert Invoice.objects.filter(lease=a, period_start=add_months(THIS_MONTH, 2)).count() == 1
    later.refresh_from_db()
    assert later.status == Invoice.Status.PAID
    assert Invoice.objects.filter(lease=a).exclude(status=Invoice.Status.VOID).count() == 4


def test_a_fully_paid_month_can_still_take_an_advance(house):
    a = house["a"]
    current = bill(a, THIS_MONTH)
    record_payment(invoice=current, amount=Decimal("1000.00"), method="cash", paid_on=THIS_MONTH)
    a_row = row_id(house, "Tenant 2A")
    assert record(house["admin"], house, [line(a_row, "1000.00")]).status_code == 201
    assert Invoice.objects.get(lease=a, period_start=NEXT).status == Invoice.Status.PAID


def test_advance_stops_at_a_month_with_an_online_payment_pending(house):
    a = house["a"]
    pending_collection(bill(a, NEXT), house["org"])
    a_row = row_id(house, "Tenant 2A")
    response = preview(house["admin"], house, [line(a_row, "2000.00")])
    data = response.json()["response_data"]
    assert not data["ok"] and "being confirmed" in data["errors"][0]
    assert preview(house["admin"], house, [line(a_row, "1000.00")]).json()["response_data"]["ok"]


def test_advance_never_goes_past_twelve_months_or_the_lease_end(house):
    a = house["a"]
    Lease.objects.filter(pk=a.pk).update(end_date=add_months(THIS_MONTH, 30))
    a_row = row_id(house, "Tenant 2A")
    ok = preview(house["admin"], house, [line(a_row, "13000.00")]).json()["response_data"]
    assert ok["ok"] and len(ok["rows"][0]["allocations"]) == 13
    too_much = preview(house["admin"], house, [line(a_row, "13000.01")]).json()["response_data"]
    assert not too_much["ok"] and "only 13000.00" in too_much["errors"][0]
    Lease.objects.filter(pk=a.pk).update(end_date=NEXT.replace(day=20))
    short = preview(house["admin"], house, [line(a_row, "3000.00")]).json()["response_data"]
    assert not short["ok"] and "only 2000.00" in short["errors"][0]


def test_an_ended_lease_is_not_billed_ahead_of_the_current_month(house):
    a = house["a"]
    Lease.objects.filter(pk=a.pk).update(status=Lease.Status.ENDED)
    a_row = row_id(house, "Tenant 2A")
    data = preview(house["admin"], house, [line(a_row, "2000.00")]).json()["response_data"]
    assert not data["ok"]


def test_advance_crosses_from_a_lease_into_its_renewal(house):
    a, renewal = renewal_pair(house, parent_billed=True)
    a_row = row_id(house, "Tenant 2A", LAST_MONTH)
    response = record(house["admin"], house, [line(a_row, "2000.00")], month=LAST_MONTH)
    assert response.status_code == 201, response.content
    assert Invoice.objects.get(lease=a, period_start=LAST_MONTH).status == Invoice.Status.PAID
    assert Invoice.objects.get(lease=renewal, period_start=THIS_MONTH).status == Invoice.Status.PAID


def test_two_rows_reaching_the_same_month_of_one_tenancy_are_refused(house, monkeypatch):
    # Rows are one per tenancy and month, so this only happens if the sheet ever
    # produced two for one chain; the batch check must still refuse it.
    book = checklist.load_book(
        Lease.objects.all(), Invoice.objects.all(), house["property"].pk, THIS_MONTH
    )
    real = checklist.sheet_rows(book)
    a_row = next(r for r in real if r["lease"].pk == house["a"].pk)
    twin = {**a_row, "row": "lease:00000000-0000-0000-0000-000000000000"}
    monkeypatch.setattr(checklist, "sheet_rows", lambda _book: [*real, twin])
    rows = [
        {
            "row": a_row["row"],
            "amount": Decimal("2000.00"),
            "paid_on": THIS_MONTH,
            "method": "cash",
            "reference": "",
        },
        {
            "row": twin["row"],
            "amount": Decimal("1000.00"),
            "paid_on": THIS_MONTH,
            "method": "cash",
            "reference": "",
        },
    ]
    _, errors = checklist.plan_batch(book, rows, send_receipts=False)
    assert any("both pay" in error for error in errors)


# Safety ---------------------------------------------------------------------------------


def test_a_change_after_review_is_refused_and_nothing_is_written(house):
    a = house["a"]
    current = bill(a, THIS_MONTH)
    a_row = row_id(house, "Tenant 2A")
    review = preview(house["admin"], house, [line(a_row, "1000.00")]).json()["response_data"]
    record_payment(invoice=current, amount=Decimal("100.00"), method="cash", paid_on=THIS_MONTH)
    response = record(house["admin"], house, [line(a_row, "900.00")], review=review["review"])
    assert response.status_code == 409
    assert Payment.objects.count() == 1


def test_details_changed_after_review_are_refused(house):
    a_row = row_id(house, "Tenant 2A")
    review = preview(house["admin"], house, [line(a_row, "1000.00")]).json()["response_data"]
    response = record(
        house["admin"],
        house,
        [line(a_row, "1000.00", method="bank_transfer")],
        review=review["review"],
    )
    assert response.status_code == 409
    assert not Payment.objects.exists()


def test_a_retry_records_nothing_twice_and_reordered_rows_are_the_same_request(house):
    a_row, b_row = row_id(house, "Tenant 2A"), row_id(house, "Tenant 2B")
    rows = [line(a_row, "1000.00"), line(b_row, "1500.00")]
    review = preview(house["admin"], house, rows).json()["response_data"]["review"]
    op = uuid.uuid4()
    first = record(house["admin"], house, rows, review=review, operation_id=op)
    assert first.status_code == 201
    again = record(house["admin"], house, rows[::-1], review=review, operation_id=op)
    assert again.status_code == 200
    assert [r["id"] for r in again.json()["response_data"]] == [
        r["id"] for r in first.json()["response_data"]
    ]
    changed = record(house["admin"], house, [line(a_row, "1000.00")], operation_id=op)
    assert changed.status_code == 400
    assert Payment.objects.count() == 2


def test_an_operation_id_used_by_another_payment_tool_is_refused(house):
    a = house["a"]
    bill(a, THIS_MONTH)
    op = uuid.uuid4()
    first = house["admin"].post(
        "/api/v1/billing/payments/record/",
        {
            "tenant": str(a.tenant.public_id),
            "amount": "100.00",
            "method": "cash",
            "operation_id": str(op),
        },
        format="json",
    )
    assert first.status_code == 201, first.content
    b_row = row_id(house, "Tenant 2B")
    response = record(house["admin"], house, [line(b_row, "1500.00")], operation_id=op)
    assert response.status_code == 400
    assert Payment.objects.count() == 1


def test_rows_from_another_property_month_or_twice_are_refused(house):
    a_row = row_id(house, "Tenant 2A")
    twice = preview(house["admin"], house, [line(a_row, "10.00"), line(a_row, "10.00")])
    assert twice.status_code == 400
    unknown = preview(
        house["admin"], house, [line("lease:00000000-0000-0000-0000-000000000000", "10.00")]
    ).json()["response_data"]
    assert not unknown["ok"]
    future = preview(house["admin"], house, [line(a_row, "10.00")], month=add_months(THIS_MONTH, 2))
    assert future.status_code == 400


def test_other_workspaces_and_unassigned_managers_cannot_see_or_record(house):
    a_row = row_id(house, "Tenant 2A")
    outsider = member_client(Organization.objects.create(name="Other"), "landlord", "outsider")
    unassigned = member_client(house["org"], "manager", "checklist-unassigned")
    for client in (outsider, unassigned):
        assert sheet(client, house).status_code == 404
        assert preview(client, house, [line(a_row, "10.00")]).status_code == 404
        response = record(client, house, [line(a_row, "10.00")], review="0" * 64)
        assert response.status_code == 404
    assert not Payment.objects.exists()


def test_preview_query_count_does_not_grow_with_rows(house):
    a_row = row_id(house, "Tenant 2A")
    with CaptureQueriesContext(connection) as small:
        preview(house["admin"], house, [line(a_row, "1000.00")])
    ids = [a_row, row_id(house, "Tenant 2B")]
    for n in range(3, 9):
        lease = make_lease(house["org"], unit_name=f"4{n}", phone=f"+26097400020{n}")
        ids.append(row_id(house, lease.tenant.full_name))
    with CaptureQueriesContext(connection) as large:
        response = preview(house["admin"], house, [line(i, "500.00") for i in ids])
    assert response.json()["response_data"]["ok"]
    assert len(large.captured_queries) == len(small.captured_queries)


def test_record_cost_is_a_fixed_number_of_queries_per_month_recorded(house):
    counts = []
    for n, lease in enumerate(
        [make_lease(house["org"], unit_name=f"5{i}", phone=f"+26097400030{i}") for i in range(3)],
        start=1,
    ):
        rid = row_id(house, lease.tenant.full_name)
        rows = [line(rid, str(lease.monthly_rent * n))]
        review = preview(house["admin"], house, rows).json()["response_data"]["review"]
        with CaptureQueriesContext(connection) as ctx:
            assert record(house["admin"], house, rows, review=review).status_code == 201
        counts.append(len(ctx.captured_queries))
    assert counts[2] - counts[1] == counts[1] - counts[0]


# Codex review, 6 Dec: eligibility applies to invoices that already exist too ------------


def test_an_invoice_after_a_lease_ended_early_is_not_offered(house):
    a = house["a"]
    bill(a, THIS_MONTH)
    Lease.objects.filter(pk=a.pk).update(
        status=Lease.Status.ENDED, ended_at=timezone.now() - timedelta(days=45)
    )
    # 45 days ago is always in an earlier month, so this month is after the lease ended.
    assert "Tenant 2A" not in rows_of(sheet(house["admin"], house))


def test_an_ended_lease_cannot_pay_ahead_into_an_invoice_that_already_exists(house):
    a = house["a"]
    bill(a, THIS_MONTH)
    bill(a, NEXT)
    a_row = row_id(house, "Tenant 2A")
    Lease.objects.filter(pk=a.pk).update(status=Lease.Status.ENDED, ended_at=timezone.now())
    data = preview(house["admin"], house, [line(a_row, "2000.00")]).json()["response_data"]
    assert not data["ok"]
    still_owed = preview(house["admin"], house, [line(a_row, "1000.00")]).json()["response_data"]
    assert still_owed["ok"], "this month's debt inside the lease can still be recorded"
    assert "Tenant 2A" not in rows_of(sheet(house["admin"], house, NEXT))


@pytest.mark.parametrize(
    "params",
    [
        {"property": "not-a-uuid", "month": f"{THIS_MONTH:%Y-%m}"},
        {"month": f"{THIS_MONTH:%Y-%m}"},
        {"property": "PROPERTY", "month": "9999-12"},
        {"property": "PROPERTY", "month": "nonsense"},
        {"property": "PROPERTY"},
    ],
)
def test_bad_sheet_parameters_are_a_400_not_a_server_error(house, params):
    params = {
        k: (str(house["property"].public_id) if v == "PROPERTY" else v) for k, v in params.items()
    }
    response = house["admin"].get(f"{BASE}/", params)
    assert response.status_code == 400, response.content


def test_paying_ahead_is_limited_to_twelve_calendar_months_even_when_some_are_paid(house):
    a = house["a"]
    Lease.objects.filter(pk=a.pk).update(end_date=add_months(THIS_MONTH, 30))
    paid = bill(a, NEXT)
    record_payment(invoice=paid, amount=Decimal("1000.00"), method="cash", paid_on=THIS_MONTH)
    a_row = row_id(house, "Tenant 2A")
    # This month + 12 calendar months ahead, one of them already paid = 12 payable months.
    ok = preview(house["admin"], house, [line(a_row, "12000.00")]).json()["response_data"]
    assert ok["ok"] and len(ok["rows"][0]["allocations"]) == 12
    over = preview(house["admin"], house, [line(a_row, "12000.01")]).json()["response_data"]
    assert not over["ok"]
