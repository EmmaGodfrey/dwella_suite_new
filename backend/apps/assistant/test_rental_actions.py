from uuid import uuid4

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import HandyActionExecution
from apps.billing.models import MonthlyCharge
from apps.billing.tests import THIS_MONTH, make_lease
from apps.organizations.models import PropertyAssignment
from apps.properties.models import RoomGroup, Unit
from apps.tenants.models import TenantAccommodationDetails

from .test_actions import JWT_SETTINGS, client_for, workspace_user

pytestmark = [pytest.mark.django_db]
BASE = "/api/v1/assistant/"


@pytest.fixture(autouse=True)
def enable_rental_actions(db):
    from django.core.cache import cache

    from apps.audit.models import PlatformSettings

    cache.clear()
    PlatformSettings.objects.update_or_create(pk=1, defaults={"handy_agent_enabled": True})


@JWT_SETTINGS
def test_contact_only_update_and_retry_require_current_property_access():
    user, org, membership = workspace_user("manager")
    lease = make_lease(org)
    assignment = PropertyAssignment.objects.create(
        organization=org, membership=membership, property=lease.unit.property
    )
    client = client_for(user, org)
    path = f"{BASE}tenants/{lease.tenant.public_id}/accommodation/"
    data = {"sponsor_name": "Parent", "sponsor_phone": "0971234567", "institution": "College"}
    response = client.post(path, data, format="json", HTTP_IDEMPOTENCY_KEY="contact-update-1")
    assert response.status_code == 201, response.data
    assert (
        TenantAccommodationDetails.objects.get(tenant=lease.tenant).sponsor_phone == "+260971234567"
    )
    assert lease.tenant.user_id is None
    assert (
        client.post(path, data, format="json", HTTP_IDEMPOTENCY_KEY="contact-update-1").status_code
        == 201
    )
    assert HandyActionExecution.objects.count() == 1
    lookup_path = f"{BASE}tenants/accommodation/lookup/"
    lookup_data = {"tenant": str(lease.tenant.public_id)}
    lookup = client.post(lookup_path, lookup_data, format="json")
    assert lookup.status_code == 200, lookup.data
    assert lookup.data["sponsor_name"] == "Parent"
    assert lookup["Cache-Control"] == "private, no-store"
    assert HandyActionExecution.objects.count() == 1  # Reads create no write/replay record.
    assignment.delete()
    assert client.post(lookup_path, lookup_data, format="json").status_code == 404
    assert (
        client.post(path, data, format="json", HTTP_IDEMPOTENCY_KEY="contact-update-1").status_code
        == 404
    )


@JWT_SETTINGS
def test_workspace_settings_replay_after_admin_demotion_is_forbidden():
    user, org, membership = workspace_user()
    client = client_for(user, org)
    data = {"rental_profile": {"preset": "student"}}
    response = client.post(
        f"{BASE}rental-settings/", data, format="json", HTTP_IDEMPOTENCY_KEY="profile-setting-1"
    )
    assert response.status_code == 201, response.data
    org.refresh_from_db()
    assert org.rental_profile == {"preset": "student"}
    membership.role = "manager"
    membership.save()
    assert (
        client.post(
            f"{BASE}rental-settings/", data, format="json", HTTP_IDEMPOTENCY_KEY="profile-setting-1"
        ).status_code
        == 403
    )


@JWT_SETTINGS
def test_bed_preview_confirmation_and_idempotent_repeat():
    user, org, _ = workspace_user()
    lease = make_lease(org)
    room = RoomGroup.objects.create(
        organization=org, property=lease.unit.property, name="Room 1", arrangement="beds"
    )
    client = client_for(user, org)
    path = f"{BASE}rooms/{room.public_id}/add-beds/"
    data = {"names": ["Bed 1", "Bed 2"], "rent_amount": "500.00"}
    before = Unit.objects.count()
    assert client.post(path, data, format="json").status_code == 200
    assert Unit.objects.count() == before
    data["confirm"] = True
    response = client.post(path, data, format="json", HTTP_IDEMPOTENCY_KEY="bed-confirm-1")
    assert response.status_code == 201, response.data
    assert response.data["count"] == 2
    assert Unit.objects.count() == before + 2
    assert (
        client.post(path, data, format="json", HTTP_IDEMPOTENCY_KEY="bed-confirm-1").status_code
        == 201
    )
    assert Unit.objects.count() == before + 2
    assert (
        client.post(path, data, format="json", HTTP_IDEMPOTENCY_KEY="bed-confirm-2").status_code
        == 400
    )


@JWT_SETTINGS
def test_monthly_actions_share_scopes_and_validate_dates_amounts():
    user, org, membership = workspace_user("manager")
    lease = make_lease(org)
    assignment = PropertyAssignment.objects.create(
        organization=org, membership=membership, property=lease.unit.property
    )
    client = client_for(user, org)
    data = {
        "lease": str(lease.public_id),
        "name": "Water",
        "amount": "100",
        "kind": "utility",
        "start_month": str(THIS_MONTH),
    }
    created = client.post(f"{BASE}monthly-charges/", data, format="json")
    assert created.status_code == 201, created.data
    charge = MonthlyCharge.objects.get(public_id=created.data["id"])
    lookup = client.post(
        f"{BASE}monthly-charges/lookup/", {"lease": str(lease.public_id)}, format="json"
    )
    assert lookup.status_code == 200 and len(lookup.data["charges"]) == 1
    path = f"{BASE}monthly-charges/{charge.public_id}/"
    assert client.post(path, {"amount": "-5"}, format="json").status_code == 400
    response = client.post(
        path, {"amount": "125"}, format="json", HTTP_IDEMPOTENCY_KEY="monthly-edit-1"
    )
    assert response.status_code == 201, response.data
    assignment.delete()
    assert (
        client.post(
            path, {"amount": "125"}, format="json", HTTP_IDEMPOTENCY_KEY="monthly-edit-1"
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"{BASE}monthly-charges/lookup/", {"lease": str(lease.public_id)}, format="json"
        ).status_code
        == 404
    )


@JWT_SETTINGS
def test_rental_settings_property_authority_and_unknown_scope():
    user, org, membership = workspace_user("manager")
    lease = make_lease(org)
    PropertyAssignment.objects.create(
        organization=org, membership=membership, property=lease.unit.property
    )
    client = client_for(user, org)
    path = f"{BASE}properties/{lease.unit.property.public_id}/rental-settings/"
    assert (
        client.post(path, {"rental_profile": {"preset": "student"}}, format="json").status_code
        == 403
    )
    assert (
        client.post(
            path,
            {"monthly_charge_defaults": [{"name": "Water", "amount": "30", "kind": "utility"}]},
            format="json",
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"{BASE}rental-settings/lookup/", {"property": str(uuid4())}, format="json"
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"{BASE}rental-settings/lookup/", {"property": "bad"}, format="json"
        ).status_code
        == 400
    )
    assert APIClient().post(f"{BASE}rental-settings/lookup/", {}, format="json").status_code == 401
