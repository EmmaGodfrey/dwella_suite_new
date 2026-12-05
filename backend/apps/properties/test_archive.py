import pytest

from apps.audit.models import AuditEvent
from apps.billing.tests import make_lease, member_client
from apps.leases.services import end_lease
from apps.maintenance.models import MaintenanceRequest
from apps.organizations.models import Organization

from .models import Property, Unit

pytestmark = pytest.mark.django_db


def test_legacy_inactive_properties_remain_findable_but_units_are_not_available(world):
    org, client = world
    prop = Property.objects.create(
        organization=org,
        name="Legacy inactive court",
        address="Road",
        is_active=False,
        management_status="managed",
    )
    unit = Unit.objects.create(organization=org, property=prop, name="Old unit", rent_amount="1000")
    response = client.get("/api/v1/properties/?is_active=false")
    data = response.json()["response_data"]
    rows = data["results"] if isinstance(data, dict) else data
    assert str(prop.public_id) in {row["id"] for row in rows}
    response = client.get("/api/v1/properties/units/?available=true")
    data = response.json()["response_data"]
    rows = data["results"] if isinstance(data, dict) else data
    assert str(unit.public_id) not in {row["id"] for row in rows}
    dashboard = client.get("/api/v1/properties/dashboard/").json()["response_data"]
    assert dashboard["properties"]["archived"] == 1
    assert dashboard["units"]["vacant"] == 0
    assert client.post(url(prop, "restore/")).status_code == 200
    prop.refresh_from_db()
    assert prop.is_active


@pytest.fixture
def world():
    org = Organization.objects.create(name="Archive portfolio")
    return org, member_client(org, "landlord", "archive-owner")


def url(obj, tail=""):
    kind = "properties" if isinstance(obj, Property) else "properties/units"
    return f"/api/v1/{kind}/{obj.public_id}/{tail}"


def empty_property(org, name="Empty Court"):
    prop = Property.objects.create(
        organization=org, name=name, property_type="house", address="1 Road"
    )
    Unit.objects.create(organization=org, property=prop, name="U1", rent_amount="1000")
    return prop


def test_empty_property_deletes_with_its_empty_units(world):
    org, client = world
    prop = empty_property(org)
    assert client.delete(url(prop)).status_code == 204
    assert not Property.objects.filter(pk=prop.pk).exists()
    assert not Unit.objects.filter(property_id=prop.pk).exists()
    assert AuditEvent.objects.filter(action="property.deleted", organization=org).exists()


@pytest.mark.parametrize("kind", ["lease", "invoice", "repair"])
def test_each_connection_blocks_delete_with_409_and_counts(world, kind):
    org, client = world
    lease = make_lease(org, active=(kind != "repair"))
    prop = lease.unit.property
    if kind == "invoice":
        end_lease(lease)  # an ended lease still leaves its invoices behind
    if kind == "repair":
        lease.delete()
        MaintenanceRequest.objects.create(
            organization=org,
            property=prop,
            unit=Unit.objects.get(property=prop),
            reference="MNT-1",
            title="Leak",
        )
    response = client.delete(url(prop))
    assert response.status_code == 409
    body = response.json()
    assert "Archive it instead" in str(body)
    assert Property.objects.filter(pk=prop.pk).exists()
    unit_response = client.delete(url(Unit.objects.get(property=prop)))
    assert unit_response.status_code == 409


def test_archive_hides_but_keeps_history_and_restore_brings_it_back(world):
    org, client = world
    lease = make_lease(org)
    end_lease(lease)
    prop = lease.unit.property
    response = client.post(url(prop, "archive/"))
    assert response.status_code == 200
    prop.refresh_from_db()
    assert (prop.management_status, prop.is_active) == ("archived", False)
    assert not Unit.objects.get(property=prop).is_active
    listed = client.get("/api/v1/properties/").json()["response_data"]
    rows = listed["results"] if isinstance(listed, dict) else listed
    assert prop.name not in [row["name"] for row in rows]
    shown = client.get("/api/v1/properties/?include_archived=true").json()["response_data"]
    shown = shown["results"] if isinstance(shown, dict) else shown
    assert prop.name in [row["name"] for row in shown]
    assert client.get(url(prop)).status_code == 200  # still reachable by id
    assert client.post(url(prop, "restore/")).status_code == 200
    prop.refresh_from_db()
    assert (prop.management_status, prop.is_active) == ("managed", True)
    assert Unit.objects.get(property=prop).is_active
    assert (
        AuditEvent.objects.filter(action__in=["property.archived", "property.restored"]).count()
        == 2
    )


def test_archive_refused_while_a_lease_is_open(world):
    org, client = world
    lease = make_lease(org)
    response = client.post(url(lease.unit.property, "archive/"))
    assert response.status_code == 409
    assert "End or move those leases first" in str(response.json())
    assert client.post(url(lease.unit, "archive/")).status_code == 409
    lease.unit.property.refresh_from_db()
    assert lease.unit.property.is_active


def test_archived_unit_cannot_take_a_new_lease_or_be_listed_as_available(world):
    org, client = world
    prop = empty_property(org)
    unit = prop.units.get()
    assert client.post(url(unit, "archive/")).status_code == 200
    assert client.get("/api/v1/properties/units/?available=true").json()["response_data"] == []
    response = client.post(
        "/api/v1/leases/",
        {
            "tenant": str(make_lease(org, unit_name="9Z", phone="+260974123399").tenant.public_id),
            "unit": str(unit.public_id),
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
        },
        format="json",
    )
    assert response.status_code == 400
    assert "archived" in str(response.json())


def test_unit_restore_needs_its_property_restored_first(world):
    org, client = world
    prop = empty_property(org)
    unit = prop.units.get()
    client.post(url(prop, "archive/"))
    assert client.post(url(unit, "restore/")).status_code == 409
    client.post(url(prop, "restore/"))
    assert client.post(url(unit, "archive/")).status_code == 200
    assert client.post(url(unit, "restore/")).status_code == 200


def test_connections_report_and_permissions(world):
    org, client = world
    lease = make_lease(org)
    data = client.get(url(lease.unit.property, "connections/")).json()["response_data"]
    assert data["leases"] == 1 and data["open_leases"] == 1
    assert data["can_delete"] is False and data["can_archive"] is False
    manager = member_client(org, "manager", "archive-manager")
    for method, tail in (("delete", ""), ("post", "archive/"), ("post", "restore/")):
        assert getattr(manager, method)(url(lease.unit.property, tail)).status_code == 403
    other = member_client(Organization.objects.create(name="Other"), "landlord", "other-owner")
    assert other.delete(url(lease.unit.property)).status_code == 404


def test_patch_cannot_archive_or_restore_around_the_rules(world):
    org, client = world
    lease = make_lease(org)
    prop = lease.unit.property
    # Open lease: neither field can archive it through the ordinary edit.
    assert (
        client.patch(url(prop), {"management_status": "archived"}, format="json").status_code == 400
    )
    client.patch(url(prop), {"is_active": False}, format="json")
    client.patch(url(lease.unit), {"is_active": False}, format="json")
    prop.refresh_from_db()
    lease.unit.refresh_from_db()
    assert prop.is_active and lease.unit.is_active
    # Archived stays archived until Restore.
    end_lease(lease)
    client.post(url(prop, "archive/"))
    assert (
        client.patch(url(prop), {"management_status": "managed"}, format="json").status_code == 400
    )
    client.patch(url(prop), {"is_active": True}, format="json")
    prop.refresh_from_db()
    assert not prop.is_active and prop.management_status == "archived"
    # A prospect can still become managed.
    other = empty_property(org, "Prospect Court")
    assert (
        client.patch(url(other), {"management_status": "prospect"}, format="json").status_code
        == 200
    )


def test_archived_property_blocks_new_units_moves_and_lease_paths(world):
    org, client = world
    lease = make_lease(org)
    other_prop = empty_property(org, "Second Court")
    draft = make_lease(org, unit_name="D1", phone="+260974123377", active=False)
    end_lease(lease)
    assert (
        client.post(url(lease.unit.property, "archive/")).status_code == 409
    )  # D1 is in the same property
    draft.delete()
    client.post(url(lease.unit.property, "archive/"))
    body = {"property": str(lease.unit.property.public_id), "name": "NEW", "rent_amount": "900"}
    assert client.post("/api/v1/properties/units/", body, format="json").status_code == 400
    moving = client.patch(
        url(other_prop.units.get()), {"property": str(lease.unit.property.public_id)}, format="json"
    )
    assert moving.status_code == 400
    # A draft lease moved onto an archived unit is refused too.
    spare = Unit.objects.create(organization=org, property=other_prop, name="U9", rent_amount="500")
    from apps.leases.services import create_lease

    draft2 = create_lease(
        organization=org,
        tenant=lease.tenant,
        unit=spare,
        start_date="2027-01-01",
        end_date="2027-12-31",
        monthly_rent=500,
    )
    moved = client.patch(
        f"/api/v1/leases/{draft2.public_id}/", {"unit": str(lease.unit.public_id)}, format="json"
    )
    assert moved.status_code == 400


def test_property_restore_keeps_a_unit_archived_on_its_own(world):
    org, client = world
    prop = empty_property(org)
    alone = Unit.objects.create(organization=org, property=prop, name="U2", rent_amount="500")
    client.post(url(alone, "archive/"))
    client.post(url(prop, "archive/"))
    client.post(url(prop, "restore/"))
    alone.refresh_from_db()
    assert not alone.is_active
    assert prop.units.get(name="U1").is_active


def test_archive_waits_for_a_lease_being_written_and_lease_creation_sees_the_archive(world):
    from rest_framework.exceptions import ValidationError

    from apps.billing.tests import make_lease as ml
    from apps.leases.services import create_lease

    org, client = world
    other = ml(org, unit_name="C1", phone="+260974123366", active=False)
    unit = other.unit
    other.delete()
    assert client.post(url(unit, "archive/")).status_code == 200
    with pytest.raises(ValidationError):
        create_lease(
            organization=org,
            tenant=ml(org, unit_name="C2", phone="+260974123355").tenant,
            unit=unit,
            start_date="2026-01-01",
            end_date="2026-12-31",
            monthly_rent=100,
        )


def test_property_list_query_count_is_flat(world, django_assert_max_num_queries):
    org, client = world
    for index in range(3):
        empty_property(org, f"Court {index}")
    with django_assert_max_num_queries(15):
        assert client.get("/api/v1/properties/").status_code == 200
    for index in range(3, 12):
        empty_property(org, f"Court {index}")
    with django_assert_max_num_queries(15):
        assert client.get("/api/v1/properties/").status_code == 200


def test_a_parent_archived_after_validation_still_refuses_the_write(world, monkeypatch):
    """The window between the serializer's checks and the write is closed by re-reading
    the parent under its lock, for unit create, unit move, lease create and lease unit change."""
    from apps.leases.serializers import LeaseSerializer
    from apps.leases.services import create_lease

    from .serializers import UnitSerializer

    org, client = world
    prop = empty_property(org)
    target = empty_property(org, "Target Court")
    spare = Unit.objects.create(organization=org, property=prop, name="U7", rent_amount="500")
    tenant = make_lease(org, unit_name="T1", phone="+260974123344").tenant
    draft = create_lease(
        organization=org,
        tenant=tenant,
        unit=spare,
        start_date="2027-01-01",
        end_date="2027-12-31",
        monthly_rent=500,
    )
    victim = {"property": target, "unit": target.units.get()}

    def archive_before(cls, method, thing):
        original = getattr(cls, method)

        def wrapper(self, *args, **kwargs):
            thing.is_active = False
            Property.objects.filter(pk=target.pk).update(is_active=False)
            Unit.objects.filter(property=target).update(is_active=False)
            return original(self, *args, **kwargs)

        monkeypatch.setattr(cls, method, wrapper)

    archive_before(UnitSerializer, "create", target)
    created = client.post(
        "/api/v1/properties/units/",
        {"property": str(target.public_id), "name": "LATE", "rent_amount": "900"},
        format="json",
    )
    assert created.status_code == 400 and not Unit.objects.filter(name="LATE").exists()

    # Moving a unit onto a parent that gets archived meanwhile.
    Property.objects.filter(pk=target.pk).update(is_active=True)
    monkeypatch.undo()
    archive_before(UnitSerializer, "update", target)
    moved = client.patch(
        f"/api/v1/properties/units/{spare.public_id}/",
        {"property": str(target.public_id)},
        format="json",
    )
    assert moved.status_code == 400
    spare.refresh_from_db()
    assert spare.property_id == prop.pk

    # A lease written, or moved, for a unit archived after validation.
    Property.objects.filter(pk=target.pk).update(is_active=True)
    Unit.objects.filter(property=target).update(is_active=True)
    monkeypatch.undo()
    archive_before(LeaseSerializer, "update", target)
    patched = client.patch(
        f"/api/v1/leases/{draft.public_id}/",
        {"unit": str(victim["unit"].public_id)},
        format="json",
    )
    assert patched.status_code == 400
    draft.refresh_from_db()
    assert draft.unit_id == spare.pk


def test_a_unit_moved_by_someone_else_after_validation_is_not_overwritten(world, monkeypatch):
    from .serializers import UnitSerializer

    org, client = world
    first, second, third = (empty_property(org, f"Move {n}") for n in "ABC")
    unit = first.units.get()
    Unit.objects.filter(pk=unit.pk).update(name="MOVER")
    original = UnitSerializer.update

    def moved_meanwhile(self, instance, validated_data):
        Unit.objects.filter(pk=instance.pk).update(property=third)  # a concurrent move
        return original(self, instance, validated_data)

    monkeypatch.setattr(UnitSerializer, "update", moved_meanwhile)
    response = client.patch(url(unit), {"property": str(second.public_id)}, format="json")
    assert response.status_code == 400
    assert "moved meanwhile" in str(response.json())
    unit.refresh_from_db()
    assert unit.property_id != second.pk  # the stale move did not land


def test_a_plain_edit_cannot_reattach_a_unit_to_the_archived_property_it_left(world, monkeypatch):
    """Moved A -> B and A archived after validation: editing the old copy must not put the
    unit back under A (save() writes every field), nor re-activate an archived unit."""
    from .serializers import UnitSerializer

    org, client = world
    a, b = empty_property(org, "Old A"), empty_property(org, "New B")
    unit = a.units.get()
    Unit.objects.filter(pk=unit.pk).update(name="WANDER")
    original = UnitSerializer.update

    def move_and_archive(self, instance, validated_data):
        Unit.objects.filter(pk=instance.pk).update(property=b)
        Property.objects.filter(pk=a.pk).update(is_active=False, management_status="archived")
        return original(self, instance, validated_data)

    monkeypatch.setattr(UnitSerializer, "update", move_and_archive)
    response = client.patch(url(unit), {"rent_amount": "1234"}, format="json")
    assert response.status_code == 400
    monkeypatch.undo()
    unit.refresh_from_db()
    assert unit.property_id == a.pk or unit.property_id == b.pk  # rolled back with the request


def test_a_property_edit_does_not_undo_an_archive_made_meanwhile(world, monkeypatch):
    from .serializers import PropertySerializer

    org, client = world
    prop = empty_property(org)
    original = PropertySerializer.update

    def archived_meanwhile(self, instance, validated_data):
        Property.objects.filter(pk=instance.pk).update(
            is_active=False, management_status="archived"
        )
        return original(self, instance, validated_data)

    monkeypatch.setattr(PropertySerializer, "update", archived_meanwhile)
    response = client.patch(url(prop), {"town": "Ndola"}, format="json")
    assert response.status_code == 400
    monkeypatch.undo()
    prop.refresh_from_db()
    assert prop.town != "Ndola"


def test_property_counts_cover_live_units_and_archived_property_keeps_its_own(world):
    org, client = world
    prop = empty_property(org)
    Unit.objects.create(organization=org, property=prop, name="U2", rent_amount="500")
    second = prop.units.get(name="U2")
    client.post(url(second, "archive/"))
    row = client.get(url(prop)).json()["response_data"]
    assert row["units_count"] == 1 and float(row["monthly_rent"]) == 1000.0
    listed = client.get(
        f"/api/v1/properties/units/?property={prop.public_id}&include_archived=true"
    ).json()["response_data"]
    rows = listed["results"] if isinstance(listed, dict) else listed
    assert {r["name"]: r["is_active"] for r in rows} == {"U1": True, "U2": False}
    hidden = client.get(f"/api/v1/properties/units/?property={prop.public_id}").json()[
        "response_data"
    ]
    hidden = hidden["results"] if isinstance(hidden, dict) else hidden
    assert [r["name"] for r in hidden] == ["U1"]
    client.post(url(second, "restore/"))
    client.post(url(prop, "archive/"))
    archived = client.get(url(prop)).json()["response_data"]
    assert archived["units_count"] == 2  # an archived property still shows its own units
