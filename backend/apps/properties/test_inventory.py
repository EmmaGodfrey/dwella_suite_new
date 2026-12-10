from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.organizations.models import Organization, OrganizationMembership, PropertyAssignment
from apps.subscriptions.catalog import Resource
from apps.subscriptions.services import usage

from .models import Property, RoomGroup, Unit


@pytest.fixture
def inventory(db):
    user = get_user_model().objects.create_user(username=str(uuid4()))
    org = Organization.objects.create(name="Mixed portfolio")
    membership = OrganizationMembership.objects.create(organization=org, user=user, role="landlord")
    prop = Property.objects.create(
        organization=org, name="Boarding", property_type="house", address="Plot 1"
    )
    other = Property.objects.create(
        organization=org, name="Flats", property_type="apartment", address="Plot 2"
    )
    client = APIClient()
    client.force_authenticate(user)
    return client, org, prop, other, membership


def room(client, prop, arrangement="beds", name="Room 1"):
    response = client.post(
        "/api/v1/properties/rooms/",
        {
            "property": str(prop.public_id),
            "name": name,
            "arrangement": arrangement,
        },
        format="json",
    )
    assert response.status_code == 201, response.data
    return response.json()["response_data"]


def unit_payload(prop, group=None, kind="bed_space", name="Room 1 - Bed A"):
    payload = {
        "property": str(prop.public_id),
        "name": name,
        "rent_amount": "1500.00",
        "unit_kind": kind,
    }
    if group:
        payload["room_group"] = group["id"]
    return payload


def test_beds_grouping_and_legacy_units_keep_capacity_correct(inventory):
    client, org, prop, _, _ = inventory
    group = room(client, prop)
    assert usage(org, Resource.UNITS) == 0
    for label in ["A", "B"]:
        response = client.post(
            "/api/v1/properties/units/",
            unit_payload(prop, group, name=f"Room 1 - Bed {label}"),
            format="json",
        )
        assert response.status_code == 201, response.data
    response = client.post(
        "/api/v1/properties/units/",
        {
            "property": str(prop.public_id),
            "name": "Legacy room",
            "rent_amount": "1000",
        },
        format="json",
    )
    assert response.status_code == 201
    assert response.data["unit_kind"] == "unspecified"
    listed = client.get(f"/api/v1/properties/units/?room_group={group['id']}")
    assert len(listed.json()["response_data"]) == 2
    assert all(item["room_name"] == "Room 1" for item in listed.json()["response_data"])
    assert usage(org, Resource.UNITS) == 3
    groups = client.get(f"/api/v1/properties/rooms/?property={prop.public_id}")
    assert groups.json()["response_data"][0]["units_count"] == 2


@pytest.mark.parametrize(
    "kind,arrangement",
    [
        ("room", "beds"),
        ("bed_space", "whole_room"),
        ("flat", "beds"),
    ],
)
def test_arrangement_cannot_double_let_a_physical_room(inventory, kind, arrangement):
    client, _, prop, _, _ = inventory
    group = room(client, prop, arrangement)
    response = client.post(
        "/api/v1/properties/units/", unit_payload(prop, group, kind), format="json"
    )
    assert response.status_code == 400
    assert not Unit.objects.exists()


def test_whole_room_has_exactly_one_unit_even_when_archived(inventory):
    client, org, prop, _, _ = inventory
    group = room(client, prop, "whole_room")
    first = client.post(
        "/api/v1/properties/units/", unit_payload(prop, group, "room"), format="json"
    )
    assert first.status_code == 201
    Unit.objects.filter(organization=org).update(is_active=False)
    response = client.post(
        "/api/v1/properties/units/",
        unit_payload(prop, group, "room", name="Another name"),
        format="json",
    )
    assert response.status_code == 400
    assert Unit.objects.count() == 1
    with pytest.raises(IntegrityError), transaction.atomic():
        Unit.objects.create(
            organization=org,
            property=prop,
            name="Direct duplicate",
            rent_amount=100,
            unit_kind="room",
            room_group=RoomGroup.objects.get(public_id=group["id"]),
        )


def test_invalid_and_foreign_room_references_are_rejected(inventory):
    client, org, prop, other, _ = inventory
    group = room(client, prop)
    assert (
        client.post(
            "/api/v1/properties/units/", unit_payload(other, group), format="json"
        ).status_code
        == 400
    )
    assert (
        client.post("/api/v1/properties/units/", unit_payload(prop), format="json").status_code
        == 400
    )
    for value in ["bad-id", str(uuid4())]:
        payload = unit_payload(prop, {"id": value})
        assert client.post("/api/v1/properties/units/", payload, format="json").status_code == 400
    foreign = Organization.objects.create(name="Foreign")
    foreign_prop = Property.objects.create(
        organization=foreign, name="Private", address="Secret", property_type="house"
    )
    foreign_room = RoomGroup.objects.create(
        organization=foreign, property=foreign_prop, name="Private", arrangement="beds"
    )
    assert (
        client.post(
            "/api/v1/properties/units/",
            unit_payload(prop, {"id": str(foreign_room.public_id)}),
            format="json",
        ).status_code
        == 400
    )
    assert client.get(f"/api/v1/properties/rooms/{foreign_room.public_id}/").status_code == 404
    assert not Unit.objects.filter(organization=org).exists()


def test_group_arrangement_property_and_live_unit_are_protected(inventory):
    client, _, prop, other, _ = inventory
    group = room(client, prop)
    url = f"/api/v1/properties/rooms/{group['id']}/"
    for payload in [{"arrangement": "whole_room"}, {"property": str(other.public_id)}]:
        assert client.patch(url, payload, format="json").status_code == 400
    assert client.patch(url, {"name": "North room"}, format="json").status_code == 200
    response = client.post(
        "/api/v1/properties/units/",
        {**unit_payload(prop, group), "occupancy_status": "reserved"},
        format="json",
    )
    assert response.status_code == 201
    second = room(client, prop, name="Room 2")
    assert (
        client.patch(
            f"/api/v1/properties/units/{response.data['id']}/",
            {
                "room_group": second["id"],
            },
            format="json",
        ).status_code
        == 400
    )
    assert client.delete(url).status_code == 400


def test_legacy_occupied_unit_can_be_classified_without_repartition(inventory):
    client, org, prop, _, _ = inventory
    legacy = Unit.objects.create(
        organization=org,
        property=prop,
        name="Existing room",
        rent_amount=1000,
        occupancy_status="occupied",
    )
    response = client.patch(
        f"/api/v1/properties/units/{legacy.public_id}/", {"unit_kind": "room"}, format="json"
    )
    assert response.status_code == 200
    legacy.refresh_from_db()
    assert legacy.unit_kind == "room" and legacy.room_group_id is None


def test_scoped_manager_and_tenant_boundaries(inventory):
    client, org, prop, other, membership = inventory
    membership.role = "manager"
    membership.save()
    PropertyAssignment.objects.create(organization=org, membership=membership, property=prop)
    group = room(client, prop)
    assert (
        client.post(
            "/api/v1/properties/rooms/",
            {
                "property": str(other.public_id),
                "name": "No",
                "arrangement": "beds",
            },
            format="json",
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/properties/units/", unit_payload(prop, group), format="json"
        ).status_code
        == 201
    )
    membership.role = "tenant"
    membership.save()
    assert client.get("/api/v1/properties/rooms/").status_code == 403
    assert client.post("/api/v1/properties/rooms/", {}, format="json").status_code == 403
    client.force_authenticate(None)
    assert client.get("/api/v1/properties/rooms/").status_code in (401, 403)


def test_lists_have_flat_query_counts(inventory):
    client, org, prop, _, _ = inventory
    group = RoomGroup.objects.create(
        organization=org, property=prop, name="Beds", arrangement="beds"
    )
    Unit.objects.create(
        organization=org,
        property=prop,
        name="A",
        rent_amount=1,
        unit_kind="bed_space",
        room_group=group,
    )
    url = "/api/v1/properties/units/?page_size=50"
    with CaptureQueriesContext(connection) as small:
        assert client.get(url).status_code == 200
    Unit.objects.bulk_create(
        [
            Unit(
                organization=org,
                property=prop,
                name=f"Bed {n}",
                rent_amount=1,
                unit_kind="bed_space",
                room_group=group,
            )
            for n in range(49)
        ]
    )
    with CaptureQueriesContext(connection) as full:
        response = client.get(url)
    assert response.status_code == 200
    assert len(full) == len(small), (len(small), len(full))
    assert len(response.json()["response_data"]) == 50


def test_grouped_unit_imports_and_combined_tenancy_imports(inventory):
    client, _, prop, _, _ = inventory
    room(client, prop)
    for base, label in [
        ("/api/v1/properties/units/", "Bed A"),
        ("/api/v1/tenants/", "Bed B"),
    ]:
        suffix = "?kind=tenancies" if base.endswith("tenants/") else ""
        preview = client.post(
            base + "import-preview/" + suffix,
            {
                "csv": (
                    "property,unit,rent_amount,unit_kind,room\n"
                    f"Boarding,{label},1500,bed_space,Room 1\n"
                )
            },
            format="json",
        )
        assert preview.status_code == 200, preview.data
        data = preview.json()["response_data"]
        assert data["counts"]["ready"] == 1, data
        confirmed = client.post(
            base + "import-confirm/" + suffix,
            {"preview_token": data["preview_token"]},
            format="json",
        )
        assert confirmed.status_code == 201, confirmed.data
    assert Unit.objects.filter(unit_kind="bed_space", room_group__name="Room 1").count() == 2


def test_import_preview_is_bound_to_room_identity(inventory):
    client, org, prop, _, _ = inventory
    group = room(client, prop)
    base = "/api/v1/properties/units/"
    preview = client.post(
        base + "import-preview/",
        {
            "csv": (
                "property,unit,rent_amount,unit_kind,room\nBoarding,Bed A,1500,bed_space,Room 1\n"
            )
        },
        format="json",
    ).json()["response_data"]
    RoomGroup.objects.get(public_id=group["id"]).delete()
    RoomGroup.objects.create(organization=org, property=prop, name="Room 1", arrangement="beds")
    result = client.post(
        base + "import-confirm/", {"preview_token": preview["preview_token"]}, format="json"
    )
    assert result.status_code == 400
    assert not Unit.objects.exists()


def test_unit_import_query_count_does_not_grow_per_bed(inventory):
    from apps.imports.importers import UnitImporter
    from apps.imports.services import check

    client, org, prop, _, _ = inventory
    room(client, prop)
    rows = [
        (
            n + 2,
            {
                "property": "Boarding",
                "unit": f"Bed {n}",
                "rent_amount": "1000",
                "unit_kind": "bed_space",
                "room": "Room 1",
            },
        )
        for n in range(50)
    ]
    with CaptureQueriesContext(connection) as small:
        assert check(UnitImporter(org), rows[:1])[0]["status"] == "ready"
    with CaptureQueriesContext(connection) as full:
        assert all(r["status"] == "ready" for r in check(UnitImporter(org), rows))
    assert len(small) == len(full), (len(small), len(full))


def test_import_write_locks_properties_in_one_batch(inventory):
    from apps.imports.importers import UnitImporter
    from apps.imports.services import check

    _, org, prop, _, _ = inventory
    importer = UnitImporter(org)
    first = check(importer, [(2, {"property": prop.name, "unit": "First", "rent_amount": "1000"})])
    with CaptureQueriesContext(connection) as small:
        importer.create_many(first)
    properties = Property.objects.bulk_create(
        [
            Property(organization=org, name=f"Property {n}", address="A", property_type="house")
            for n in range(50)
        ]
    )
    rows = check(
        importer,
        [
            (n + 2, {"property": item.name, "unit": "A", "rent_amount": "1000"})
            for n, item in enumerate(properties)
        ],
    )
    with CaptureQueriesContext(connection) as full:
        importer.create_many(rows)
    assert len(small) == len(full), (len(small), len(full))


@pytest.mark.django_db(transaction=True)
def test_concurrent_whole_room_unit_creation_is_serialized():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL locking probe")
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections
    from rest_framework.exceptions import ValidationError

    from .serializers import UnitSerializer

    org = Organization.objects.create(name="Concurrent inventory")
    prop = Property.objects.create(
        organization=org, name="House", property_type="house", address="A"
    )
    group = RoomGroup.objects.create(
        organization=org, property=prop, name="Room", arrangement="whole_room"
    )
    barrier = Barrier(2)

    def create(name):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            UnitSerializer().create(
                {
                    "organization": org,
                    "property": prop,
                    "name": name,
                    "unit_kind": "room",
                    "room_group": group,
                    "rent_amount": 100,
                }
            )
            return "created"
        except ValidationError:
            return "refused"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, ["Room A", "Room B"]))
    assert sorted(results) == ["created", "refused"]
    assert Unit.objects.filter(room_group=group).count() == 1


@pytest.mark.django_db(transaction=True)
def test_room_creation_waits_for_workspace_before_locking_property():
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL locking probe")
    import time
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.db import close_old_connections

    from .serializers import RoomGroupSerializer

    org = Organization.objects.create(name="Room lock ordering")
    prop = Property.objects.create(
        organization=org, name="House", property_type="house", address="A"
    )
    ready = Event()
    worker_pid = []

    def create():
        close_old_connections()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                worker_pid.append(cursor.fetchone()[0])
            ready.set()
            return (
                RoomGroupSerializer()
                .create(
                    {
                        "organization": org,
                        "property": prop,
                        "name": "Room",
                        "arrangement": "beds",
                    }
                )
                .pk
            )
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            Organization.objects.select_for_update().get(pk=org.pk)
            future = pool.submit(create)
            assert ready.wait(timeout=10)
            for _ in range(200):
                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT EXISTS(SELECT 1 FROM pg_locks WHERE pid=%s AND NOT granted)",
                        [worker_pid[0]],
                    )
                    waiting = cursor.fetchone()[0]
                if waiting:
                    break
                time.sleep(0.025)
            assert waiting, "Room creation did not wait for the held workspace lock."
            with transaction.atomic():
                # A unit writer holding the workspace must still be able to
                # lock this property, rather than deadlocking with the room writer.
                Property.objects.select_for_update(nowait=True).get(pk=prop.pk)
        assert future.result(timeout=10)
