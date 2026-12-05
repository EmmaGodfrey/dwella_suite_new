from django.db import transaction
from rest_framework import serializers

from apps.common.serializers import OrganizationScopedSerializer
from apps.subscriptions.catalog import Resource
from apps.subscriptions.services import capacity_guard

from .models import Property, Unit
from .services import lock_property


class PropertySerializer(OrganizationScopedSerializer):
    def create(self, validated_data):
        with capacity_guard(validated_data["organization"], Resource.PROPERTIES):
            return super().create(validated_data)

    units_count = serializers.IntegerField(read_only=True)
    occupied_units = serializers.IntegerField(read_only=True)
    vacant_units = serializers.IntegerField(read_only=True)
    maintenance_units = serializers.IntegerField(read_only=True)
    reserved_units = serializers.IntegerField(read_only=True)
    monthly_rent = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    occupied_rent = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)

    def validate_management_status(self, value):
        # Archiving and restoring go through their own actions, which check open leases.
        current = self.instance.management_status if self.instance else None
        if value == Property.ManagementStatus.ARCHIVED != current or (
            current == Property.ManagementStatus.ARCHIVED and value != current
        ):
            raise serializers.ValidationError("Use Archive or Restore to change this.")
        return value

    def validate_cover_image(self, value):
        if value is None:
            return value
        if value.size > 5 * 1024 * 1024:
            raise serializers.ValidationError("Cover photo must be 5MB or smaller.")
        if value.image.format not in {"JPEG", "PNG", "WEBP"}:
            raise serializers.ValidationError("Choose a JPEG, PNG, or WebP photo.")
        if value.image.width * value.image.height > 25_000_000:
            raise serializers.ValidationError("Cover photo must be no larger than 25 megapixels.")
        return value

    class Meta:
        model = Property
        fields = [
            "id",
            "organization_id",
            "name",
            "property_type",
            "management_status",
            "address",
            "town",
            "province",
            "description",
            "cover_image",
            "units_count",
            "occupied_units",
            "vacant_units",
            "maintenance_units",
            "reserved_units",
            "monthly_rent",
            "occupied_rent",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "organization_id", "is_active", "created_at", "updated_at"]


class UnitSerializer(OrganizationScopedSerializer):
    def create(self, validated_data):
        with capacity_guard(validated_data["organization"], Resource.UNITS):
            # The guard holds the workspace lock; now the property, re-read fresh.
            if not lock_property(validated_data["property"].pk).is_active:
                raise serializers.ValidationError(
                    {"property": ["This property is archived. Restore it first."]}
                )
            return super().create(validated_data)

    def update(self, instance, validated_data):
        new = validated_data.get("property")
        if new is None or new.pk == instance.property_id:
            return super().update(instance, validated_data)
        with transaction.atomic():
            # Both properties, in id order so two opposite moves cannot cross; then the unit,
            # re-read: it may have moved since this request was validated.
            ids = sorted({instance.property_id, new.pk})
            locked = {pk: lock_property(pk) for pk in ids}
            current = Unit.objects.select_for_update().get(pk=instance.pk)
            if current.property_id != instance.property_id:
                raise serializers.ValidationError(
                    {"property": ["This unit was moved meanwhile. Reload and try again."]}
                )
            if not locked[new.pk].is_active:
                raise serializers.ValidationError(
                    {"property": ["This property is archived. Restore it first."]}
                )
            return super().update(instance, validated_data)

    property = serializers.SlugRelatedField(
        slug_field="public_id", queryset=Property.objects.none()
    )
    property_name = serializers.CharField(source="property.name", read_only=True)

    def get_fields(self):
        fields = super().get_fields()
        from apps.common.property_scope import scoped_for_view

        fields["property"].queryset = scoped_for_view(self.context.get("view"), Property)
        return fields

    def validate_property(self, value):
        moving = self.instance is None or self.instance.property_id != value.pk
        if moving and not value.is_active:
            raise serializers.ValidationError("This property is archived. Restore it first.")
        return value

    class Meta:
        model = Unit
        fields = [
            "id",
            "organization_id",
            "property",
            "property_name",
            "name",
            "bedrooms",
            "bathrooms",
            "rent_amount",
            "occupancy_status",
            "notes",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "organization_id",
            "is_active",
            "archived_with_property",
            "created_at",
            "updated_at",
        ]
