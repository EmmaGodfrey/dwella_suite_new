import pytest
from django.db import IntegrityError, transaction
from django.db.models.deletion import RestrictedError

from apps.organizations.models import Organization

from .models import Property, RoomGroup, Unit


@pytest.mark.django_db
def test_grouping_preserves_legacy_defaults_and_restricts_physical_deletion():
    org = Organization.objects.create(name="Inventory constraints")
    prop = Property.objects.create(
        organization=org, name="House", property_type="house", address="A"
    )
    group = RoomGroup.objects.create(
        organization=org, property=prop, name="Room", arrangement="beds"
    )
    legacy = Unit.objects.create(organization=org, property=prop, name="Legacy", rent_amount=100)
    assert legacy.unit_kind == "unspecified" and legacy.room_group is None
    for kind, room in [("bed_space", None), ("flat", group)]:
        with pytest.raises(IntegrityError), transaction.atomic():
            Unit.objects.create(
                organization=org,
                property=prop,
                name="Invalid",
                rent_amount=100,
                unit_kind=kind,
                room_group=room,
            )
    Unit.objects.create(
        organization=org,
        property=prop,
        name="Bed A",
        rent_amount=100,
        unit_kind="bed_space",
        room_group=group,
    )
    with pytest.raises(RestrictedError):
        group.delete()
    # Empty inventory can still be removed with its property through cascade.
    prop.delete()
    assert not Unit.objects.exists() and not RoomGroup.objects.exists()
