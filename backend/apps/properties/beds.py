from decimal import Decimal

from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from apps.subscriptions.catalog import Resource
from apps.subscriptions.services import capacity_guard

from .models import RoomGroup, Unit
from .services import lock_property


class AddBedsSerializer(serializers.Serializer):
    names = serializers.ListField(
        child=serializers.CharField(max_length=80), allow_empty=False, max_length=50
    )
    rent_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0.01")
    )
    confirm = serializers.BooleanField(default=False)

    def validate_names(self, value):
        if len({name.casefold() for name in value}) != len(value):
            raise ValidationError("Use a different name for each bed space.")
        return value


@transaction.atomic
def add_beds(room, data):
    from apps.imports.importers import UnitImporter

    with capacity_guard(room.organization, Resource.UNITS, additional=len(data["names"])):
        prop = lock_property(room.property_id)
        current = RoomGroup.objects.filter(pk=room.pk).first()
        if current is None or not prop.is_active:
            raise ValidationError("This room or property is no longer available.")
        if current.arrangement != RoomGroup.Arrangement.BEDS:
            raise ValidationError("This room is configured as a whole-room rental.")
        if Unit.objects.filter(property=prop, name__in=data["names"]).exists():
            raise ValidationError(
                {"names": ["One or more unit names already exist in this property."]}
            )
        if not data["confirm"]:
            return {
                "names": data["names"],
                "count": len(data["names"]),
                "rent_amount": data["rent_amount"],
                "created": False,
            }
        rows = [
            {
                "data": {
                    "property": prop,
                    "unit": name,
                    "rent_amount": data["rent_amount"],
                    "unit_kind": Unit.Kind.BED_SPACE,
                    "room_group": current,
                    "bedrooms": 0,
                    "bathrooms": 0,
                    "notes": "",
                }
            }
            for name in data["names"]
        ]
        units = UnitImporter(room.organization).create_many(rows)
        return {
            "ids": [str(unit.public_id) for unit in units],
            "count": len(units),
            "created": True,
        }
