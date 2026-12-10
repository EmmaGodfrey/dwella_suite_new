from uuid import uuid4

from django.db import models

from apps.common.models import OrganizationScopedModel

from .managers import PropertyManager


def property_cover_path(instance, filename):
    extension = filename.rsplit(".", 1)[-1].lower()
    return f"properties/covers/{uuid4().hex}.{extension}"


class Property(OrganizationScopedModel):
    class PropertyType(models.TextChoices):
        APARTMENT = "apartment", "Apartment"
        HOUSE = "house", "House"
        COMMERCIAL = "commercial", "Commercial"
        MIXED_USE = "mixed_use", "Mixed Use"
        LAND = "land", "Land"

    class ManagementStatus(models.TextChoices):
        MANAGED = "managed", "Managed"
        PROSPECT = "prospect", "Prospect"
        ARCHIVED = "archived", "Archived"

    name = models.CharField(max_length=180)
    property_type = models.CharField(max_length=30, choices=PropertyType.choices)
    management_status = models.CharField(
        max_length=30,
        choices=ManagementStatus.choices,
        default=ManagementStatus.MANAGED,
        db_index=True,
    )
    address = models.TextField()
    town = models.CharField(max_length=120, blank=True)
    province = models.CharField(max_length=120, blank=True)
    description = models.TextField(blank=True)
    rental_profile = models.JSONField(default=dict, blank=True)
    monthly_charge_defaults = models.JSONField(default=list, blank=True)
    requirements_changed_at = models.DateTimeField(blank=True, null=True)
    cover_image = models.ImageField(upload_to=property_cover_path, blank=True, null=True)

    objects = PropertyManager()

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "properties"
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "name"],
                name="unique_property_name_per_organization",
            )
        ]

    def __str__(self):
        return self.name


class RoomGroup(OrganizationScopedModel):
    """Physical grouping only; the room or its beds are the rentable Units."""

    class Arrangement(models.TextChoices):
        WHOLE_ROOM = "whole_room", "Whole room"
        BEDS = "beds", "Separate bed spaces"

    property = models.ForeignKey(Property, on_delete=models.CASCADE, related_name="rooms")
    name = models.CharField(max_length=80)
    arrangement = models.CharField(max_length=16, choices=Arrangement.choices)

    class Meta:
        ordering = ["property__name", "name"]
        constraints = [
            models.UniqueConstraint(fields=["property", "name"], name="unique_room_per_property")
        ]

    def __str__(self):
        return f"{self.property} - {self.name}"


class Unit(OrganizationScopedModel):
    class Kind(models.TextChoices):
        UNSPECIFIED = "unspecified", "Unspecified"
        WHOLE_PROPERTY = "whole_property", "Whole property"
        FLAT = "flat", "Flat"
        ROOM = "room", "Room"
        BED_SPACE = "bed_space", "Bed space"
        SHOP = "shop", "Shop"
        OFFICE = "office", "Office"
        LAND = "land", "Land or plot"
        OTHER = "other", "Other"

    class OccupancyStatus(models.TextChoices):
        VACANT = "vacant", "Vacant"
        OCCUPIED = "occupied", "Occupied"
        MAINTENANCE = "maintenance", "Maintenance"
        RESERVED = "reserved", "Reserved"

    property = models.ForeignKey(Property, on_delete=models.CASCADE, related_name="units")
    name = models.CharField(max_length=80)
    unit_kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.UNSPECIFIED)
    room_group = models.ForeignKey(
        RoomGroup, on_delete=models.RESTRICT, related_name="units", blank=True, null=True
    )
    bedrooms = models.PositiveSmallIntegerField(default=0)
    bathrooms = models.DecimalField(max_digits=4, decimal_places=1, default=0)
    rent_amount = models.DecimalField(max_digits=12, decimal_places=2)
    occupancy_status = models.CharField(
        max_length=30,
        choices=OccupancyStatus.choices,
        default=OccupancyStatus.VACANT,
        db_index=True,
    )
    notes = models.TextField(blank=True)
    # Set when archiving its property took this unit with it, so restoring the property
    # brings back only those, not a unit that was archived on its own earlier.
    archived_with_property = models.BooleanField(default=False)

    class Meta:
        ordering = ["property__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["property", "name"],
                name="unique_unit_name_per_property",
            ),
            models.CheckConstraint(
                condition=~models.Q(unit_kind="bed_space") | models.Q(room_group__isnull=False),
                name="bed_space_has_room",
            ),
            models.CheckConstraint(
                condition=models.Q(room_group__isnull=True)
                | models.Q(unit_kind__in=["room", "bed_space"]),
                name="room_group_has_room_or_bed",
            ),
            models.UniqueConstraint(
                fields=["room_group"], condition=models.Q(unit_kind="room"),
                name="one_unit_per_whole_room",
            ),
        ]

    def __str__(self):
        return f"{self.property} - {self.name}"
