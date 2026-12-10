"""Room inventory rules shared by the application, assistant and imports.

Writers lock the property before inspecting its rooms/units. Imports lock their
properties in ID order after the workspace capacity lock, matching unit creation.
Room arrangement/property are immutable; conversion is a separate future flow.
"""

from rest_framework.exceptions import ValidationError

from .models import RoomGroup, Unit


def validate_arrangement(*, property, unit_kind, room_group, occupied=False):
    if room_group is None:
        if unit_kind == Unit.Kind.BED_SPACE:
            raise ValidationError({"room_group": ["Choose the room containing this bed space."]})
        return
    if (
        room_group.property_id != property.pk
        or room_group.organization_id != property.organization_id
    ):
        raise ValidationError({"room_group": ["Choose a room in this unit's property."]})
    expected = (
        Unit.Kind.BED_SPACE
        if room_group.arrangement == RoomGroup.Arrangement.BEDS
        else Unit.Kind.ROOM
    )
    if unit_kind != expected:
        raise ValidationError({"unit_kind": [f"This room is configured for {expected} units."]})
    if expected == Unit.Kind.ROOM and occupied:
        raise ValidationError({"room_group": ["This whole room already has a unit."]})


def validate_unit_inventory(data, instance=None):
    """Re-check under the caller's property lock before writing."""
    property = data.get("property") or instance.property
    kind = data.get("unit_kind", instance.unit_kind if instance else Unit.Kind.UNSPECIFIED)
    group = data.get("room_group", instance.room_group if instance else None)
    if group is not None:
        try:
            group = RoomGroup.objects.select_for_update().get(pk=group.pk)
        except RoomGroup.DoesNotExist as error:
            raise ValidationError(
                {"room_group": ["The room changed. Reload and try again."]}
            ) from error
    names = Unit.objects.filter(
        property=property, name=data.get("name", instance.name if instance else "")
    )
    if instance:
        names = names.exclude(pk=instance.pk)
    if names.exists():
        raise ValidationError({"name": ["This property already has a unit with that name."]})
    occupied = False
    if group and kind == Unit.Kind.ROOM:
        siblings = Unit.objects.filter(room_group=group)
        if instance:
            siblings = siblings.exclude(pk=instance.pk)
        occupied = siblings.exists()
    validate_arrangement(property=property, unit_kind=kind, room_group=group, occupied=occupied)
    if instance:
        repartition = (
            instance.room_group_id != (group.pk if group else None)
            or instance.property_id != property.pk
            or (
                kind != instance.unit_kind
                and (
                    Unit.Kind.BED_SPACE in (instance.unit_kind, kind)
                    or (
                        instance.unit_kind != Unit.Kind.UNSPECIFIED
                        and Unit.Kind.ROOM in (instance.unit_kind, kind)
                    )
                )
            )
        )
        # History and manual occupied/reserved/maintenance holds must not be
        # relabelled into a different physical space by a metadata edit.
        if repartition and (
            instance.occupancy_status != Unit.OccupancyStatus.VACANT
            or instance.leases.exists()
            or instance.invoices.exists()
            or instance.maintenance_requests.exists()
        ):
            raise ValidationError(
                {
                    "room_group": [
                        "This unit has tenancy history or a hold. "
                        "Its rental arrangement cannot be changed."
                    ]
                }
            )
