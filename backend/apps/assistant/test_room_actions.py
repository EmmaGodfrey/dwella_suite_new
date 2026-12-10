import pytest

from apps.organizations.models import OrganizationMembership, PropertyAssignment
from apps.properties.models import Property, RoomGroup, Unit

from .test_actions import JWT_SETTINGS, client_for, workspace_user


@pytest.fixture(autouse=True)
def enabled(db, settings):
    from django.core.cache import cache

    from apps.audit.models import PlatformSettings

    cache.clear()
    PlatformSettings.objects.update_or_create(pk=1, defaults={"handy_agent_enabled": True})


@pytest.mark.django_db
@JWT_SETTINGS
def test_handy_room_lookup_unit_creation_and_retry():
    user, org, _ = workspace_user()
    prop = Property.objects.create(
        organization=org, name="Boarding", address="A", property_type="house"
    )
    client = client_for(user, org)
    payload = {"property": str(prop.public_id), "name": "Room 1", "arrangement": "beds"}
    url = "/api/v1/assistant/rooms/"
    first = client.post(url, payload, format="json", HTTP_IDEMPOTENCY_KEY="create-room-0001")
    assert first.status_code == 201, first.data
    again = client.post(url, payload, format="json", HTTP_IDEMPOTENCY_KEY="create-room-0001")
    assert again.status_code == 201, again.data
    assert again.data == first.data
    assert RoomGroup.objects.count() == 1
    found = client.post(url + "lookup/", {"property": str(prop.public_id)}, format="json")
    assert found.status_code == 200
    assert found.data["rooms"][0]["id"] == first.data["id"]
    assert found["Cache-Control"] == "private, no-store"
    unit = {
        "property": str(prop.public_id),
        "name": "Room 1 - Bed A",
        "rent_amount": "1500",
        "unit_kind": "bed_space",
        "room_group": first.data["id"],
    }
    for _ in range(2):
        created = client.post(
            "/api/v1/assistant/units/", unit, format="json", HTTP_IDEMPOTENCY_KEY="create-bed-0001"
        )
        assert created.status_code == 201, created.data
    assert Unit.objects.count() == 1
    rejected = client.post(
        "/api/v1/assistant/units/",
        {**unit, "name": "Whole room", "unit_kind": "room"},
        format="json",
    )
    assert rejected.status_code == 400


@pytest.mark.django_db
@JWT_SETTINGS
def test_handy_room_scope_is_rechecked_for_lookup_create_and_retry():
    user, org, membership = workspace_user("manager")
    prop = Property.objects.create(
        organization=org, name="Assigned", address="A", property_type="house"
    )
    PropertyAssignment.objects.create(organization=org, membership=membership, property=prop)
    client = client_for(user, org)
    payload = {"property": str(prop.public_id), "name": "Room 1", "arrangement": "whole_room"}
    assert (
        client.post(
            "/api/v1/assistant/rooms/",
            payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="scoped-room-0001",
        ).status_code
        == 201
    )
    PropertyAssignment.objects.all().delete()
    assert (
        client.post(
            "/api/v1/assistant/rooms/lookup/", {"property": str(prop.public_id)}, format="json"
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/assistant/rooms/",
            payload,
            format="json",
            HTTP_IDEMPOTENCY_KEY="scoped-room-0001",
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/assistant/rooms/", {**payload, "name": "Room 2"}, format="json"
        ).status_code
        == 400
    )
    assert RoomGroup.objects.count() == 1
    membership.role = OrganizationMembership.Role.TENANT
    membership.save()
    assert client.post(
        "/api/v1/assistant/rooms/lookup/", {"property": str(prop.public_id)}, format="json"
    ).status_code in (401, 403)


@pytest.mark.django_db
@JWT_SETTINGS
def test_handy_room_lookup_is_bounded_and_rejects_malformed_input():
    user, org, _ = workspace_user()
    prop = Property.objects.create(
        organization=org, name="Many", address="A", property_type="house"
    )
    RoomGroup.objects.bulk_create(
        [
            RoomGroup(organization=org, property=prop, name=f"Room {n}", arrangement="beds")
            for n in range(51)
        ]
    )
    client = client_for(user, org)
    url = "/api/v1/assistant/rooms/lookup/"
    found = client.post(url, {"property": str(prop.public_id)}, format="json")
    assert len(found.data["rooms"]) == 50
    assert found.data["has_more"] is True
    assert client.post(url, {"property": "invalid"}, format="json").status_code == 400
    assert client_for(user, org, actor=False).post(
        url, {"property": str(prop.public_id)}, format="json"
    ).status_code in (401, 403)
