from datetime import timedelta

import pytest
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.billing.tests import make_lease, member_client
from apps.organizations.models import Organization

from .models import Lease

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup():
    org = Organization.objects.create(name="Extension portfolio")
    return org, member_client(org, "landlord", "extend-owner"), make_lease(org)


def extend(client, lease, days=90, **body):
    body.setdefault("end_date", str(lease.end_date + timedelta(days=days)))
    return client.post(f"/api/v1/leases/{lease.public_id}/extend/", body, format="json")


def test_extend_moves_only_the_end_date_and_logs_it(setup):
    org, client, lease = setup
    old_end, rent = lease.end_date, lease.monthly_rent
    response = extend(client, lease, reason="Tenant asked for 3 more months")
    assert response.status_code == 200
    lease.refresh_from_db()
    assert lease.end_date == old_end + timedelta(days=90)
    assert (lease.monthly_rent, lease.status) == (rent, "active")
    event = AuditEvent.objects.get(action="lease.extended", organization=org)
    assert event.metadata["previous_end_date"] == old_end.isoformat()
    assert event.metadata["new_end_date"] == lease.end_date.isoformat()
    assert event.metadata["reason"] == "Tenant asked for 3 more months"
    assert event.actor is not None


@pytest.mark.parametrize("days", [0, -5])
def test_extend_must_move_the_end_date_later(setup, days):
    _, client, lease = setup
    old_end = lease.end_date
    response = extend(client, lease, days=days)
    assert response.status_code == 400
    lease.refresh_from_db()
    assert lease.end_date == old_end
    assert not AuditEvent.objects.filter(action="lease.extended").exists()


def test_extend_refuses_beyond_ten_years(setup):
    _, client, lease = setup
    assert extend(client, lease, days=366 * 11).status_code == 400


def test_extend_only_for_active_leases(setup):
    org, client, _ = setup
    draft = make_lease(org, unit_name="3A", phone="+260974123382", active=False)
    assert extend(client, draft).status_code == 400
    ended = make_lease(org, unit_name="3B", phone="+260974123383")
    Lease.objects.filter(pk=ended.pk).update(status="ended")
    assert extend(client, ended).status_code == 400


def test_extend_refused_while_a_renewal_exists(setup):
    _, client, lease = setup
    renewal = client.post(
        f"/api/v1/leases/{lease.public_id}/renew/",
        {"end_date": str(lease.end_date + timedelta(days=400))},
        format="json",
    )
    assert renewal.status_code == 201
    response = extend(client, lease)
    assert response.status_code == 400
    assert "renewal" in str(response.json()).lower()


def test_extend_needs_management_rights_and_the_right_workspace(setup):
    org, _, lease = setup
    tenant_client = member_client(org, "tenant", "extend-tenant")
    assert extend(tenant_client, lease).status_code in (403, 404)
    other = member_client(Organization.objects.create(name="Elsewhere"), "landlord", "extend-other")
    assert extend(other, lease).status_code == 404
    lease.refresh_from_db()
    assert not AuditEvent.objects.filter(action="lease.extended").exists()


def test_lease_page_lists_extensions_but_the_list_does_not(setup):
    _, client, lease = setup
    extend(client, lease, reason="More time")
    detail = client.get(f"/api/v1/leases/{lease.public_id}/").json()["response_data"]
    assert [item["reason"] for item in detail["extensions"]] == ["More time"]
    # In the workspace's local time like every other date on the page, not UTC.
    logged = AuditEvent.objects.get(action="lease.extended")
    assert detail["extensions"][0]["when"] == timezone.localtime(logged.created_at).isoformat()
    listing = client.get("/api/v1/leases/").json()["response_data"]
    rows = listing["results"] if isinstance(listing, dict) else listing
    assert all(row["extensions"] == [] for row in rows)
