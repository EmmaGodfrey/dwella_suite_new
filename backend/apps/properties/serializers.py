from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from apps.common.serializers import OrganizationScopedSerializer
from apps.organizations.rental_profiles import (
    resolve_profile,
    validate_profile,
    validate_property_use,
)
from apps.subscriptions.catalog import Resource
from apps.subscriptions.services import capacity_guard

from .inventory import validate_unit_inventory
from .models import Property, RoomGroup, Unit
from .services import lock_property, lock_workspace


class PropertySerializer(OrganizationScopedSerializer):
    def validate_monthly_charge_defaults(self, value):
        from apps.billing.monthly_charges import validate_defaults

        return validate_defaults(value)

    rental_settings = serializers.SerializerMethodField()

    def get_rental_settings(self, obj) -> dict:
        from apps.tenants.details import rental_profile_payload

        return rental_profile_payload(obj.organization, obj)

    def validate_rental_profile(self, value):
        from apps.common.property_scope import require_property_admin

        view = self.context.get("view")
        if view is not None:
            require_property_admin(view.request)
        return validate_profile(value)

    def create(self, validated_data):
        validate_property_use(
            validated_data["property_type"],
            resolve_profile(
                validated_data["organization"], override=validated_data.get("rental_profile", {})
            ),
        )
        with capacity_guard(validated_data["organization"], Resource.PROPERTIES):
            return super().create(validated_data)

    units_count = serializers.IntegerField(read_only=True)
    occupied_units = serializers.IntegerField(read_only=True)
    vacant_units = serializers.IntegerField(read_only=True)
    maintenance_units = serializers.IntegerField(read_only=True)
    reserved_units = serializers.IntegerField(read_only=True)
    monthly_rent = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    occupied_rent = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)

    def update(self, instance, validated_data):
        with transaction.atomic():
            lock_property(instance.pk)
            seen = instance.management_status
            instance.refresh_from_db()
            if instance.management_status != seen:
                raise serializers.ValidationError(
                    {
                        "management_status": [
                            "This property was archived or restored meanwhile. Reload."
                        ]
                    }
                )
            validate_property_use(
                validated_data.get("property_type", instance.property_type),
                resolve_profile(
                    instance.organization,
                    override=validated_data.get("rental_profile", instance.rental_profile),
                ),
            )
            if "rental_profile" in validated_data:
                before = resolve_profile(instance.organization, instance)
                after = resolve_profile(
                    instance.organization, override=validated_data["rental_profile"]
                )
                if after["billing_address_required"] and not before["billing_address_required"]:
                    validated_data["requirements_changed_at"] = timezone.now()
            return super().update(instance, validated_data)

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
            "rental_profile",
            "monthly_charge_defaults",
            "rental_settings",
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
    monthly_charge_defaults = serializers.JSONField(
        source="property.monthly_charge_defaults", read_only=True
    )
    rental_settings = serializers.SerializerMethodField()

    def get_rental_settings(self, obj) -> dict:
        from apps.tenants.details import rental_profile_payload

        return rental_profile_payload(obj.organization, obj.property)

    def get_unique_together_validators(self):
        # DRF makes room_group required for a conditional one-room constraint,
        # even for old ungrouped units. The locked inventory service and database
        # enforce that constraint; retain the existing property/name validator.
        return [
            validator
            for validator in super().get_unique_together_validators()
            if validator.fields != ("room_group",)
        ]

    def create(self, validated_data):
        with capacity_guard(validated_data["organization"], Resource.UNITS):
            # The guard holds the workspace lock; now the property, re-read fresh.
            if not lock_property(validated_data["property"].pk).is_active:
                raise serializers.ValidationError(
                    {"property": ["This property is archived. Restore it first."]}
                )
            validate_unit_inventory(validated_data)
            return super().create(validated_data)

    def update(self, instance, validated_data):
        # save() writes every field of the object loaded at the start of the request, so a
        # stale property or is_active would undo an archive or move made since. Lock, re-read,
        # then apply the change to the fresh row.
        new = validated_data.get("property") or instance.property
        with transaction.atomic():
            # Both properties in id order (two opposite moves cannot cross), then the unit.
            locked = {pk: lock_property(pk) for pk in sorted({instance.property_id, new.pk})}
            seen = instance.property_id
            instance.refresh_from_db()
            if instance.property_id != seen:
                raise serializers.ValidationError(
                    {"property": ["This unit was moved meanwhile. Reload and try again."]}
                )
            Unit.objects.select_for_update().get(pk=instance.pk)
            validate_unit_inventory(validated_data, instance)
            if new.pk != instance.property_id and not locked[new.pk].is_active:
                raise serializers.ValidationError(
                    {"property": ["This property is archived. Restore it first."]}
                )
            return super().update(instance, validated_data)

    property = serializers.SlugRelatedField(
        slug_field="public_id", queryset=Property.objects.none()
    )
    property_name = serializers.CharField(source="property.name", read_only=True)
    room_group = serializers.SlugRelatedField(
        slug_field="public_id", queryset=RoomGroup.objects.none(), allow_null=True, required=False
    )
    room_name = serializers.CharField(source="room_group.name", read_only=True, default=None)

    def get_fields(self):
        fields = super().get_fields()
        from apps.common.property_scope import scoped_for_view

        fields["property"].queryset = scoped_for_view(self.context.get("view"), Property)
        fields["room_group"].queryset = scoped_for_view(self.context.get("view"), RoomGroup)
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
            "unit_kind",
            "monthly_charge_defaults",
            "rental_settings",
            "room_group",
            "room_name",
            "bedrooms",
            "bathrooms",
            "rent_amount",
            "occupancy_status",
            "notes",
            "is_active",
            "created_at",
            "updated_at",
        ]

        read_only_fields = ["id", "organization_id", "is_active", "created_at", "updated_at"]


class RoomGroupSerializer(OrganizationScopedSerializer):
    property = serializers.SlugRelatedField(
        slug_field="public_id", queryset=Property.objects.none()
    )
    property_name = serializers.CharField(source="property.name", read_only=True)
    units_count = serializers.IntegerField(read_only=True)

    def get_fields(self):
        from apps.common.property_scope import scoped_for_view

        fields = super().get_fields()
        fields["property"].queryset = scoped_for_view(self.context.get("view"), Property)
        return fields

    def create(self, validated_data):
        with transaction.atomic():
            # Match unit creation/imports: workspace before property. Inserting
            # the group's workspace FK must not invert that lock order.
            lock_workspace(validated_data["organization"].pk)
            if not lock_property(validated_data["property"].pk).is_active:
                raise serializers.ValidationError({"property": ["Restore this property first."]})
            if RoomGroup.objects.filter(
                property=validated_data["property"], name=validated_data["name"]
            ).exists():
                raise serializers.ValidationError({"name": ["This room name is already in use."]})
            return super().create(validated_data)

    def update(self, instance, validated_data):
        with transaction.atomic():
            lock_workspace(instance.organization_id)
            lock_property(instance.property_id)
            instance = RoomGroup.objects.select_for_update().get(pk=instance.pk)
            if validated_data.get("property", instance.property).pk != instance.property_id:
                raise serializers.ValidationError({"property": ["A room cannot move properties."]})
            if validated_data.get("arrangement", instance.arrangement) != instance.arrangement:
                raise serializers.ValidationError(
                    {
                        "arrangement": [
                            "Room arrangement is fixed. "
                            "Whole-room/bed conversion is not available yet."
                        ]
                    }
                )
            if (
                RoomGroup.objects.filter(
                    property=instance.property, name=validated_data.get("name", instance.name)
                )
                .exclude(pk=instance.pk)
                .exists()
            ):
                raise serializers.ValidationError({"name": ["This room name is already in use."]})
            return super().update(instance, validated_data)

    class Meta:
        model = RoomGroup
        fields = [
            "id",
            "organization_id",
            "property",
            "property_name",
            "name",
            "arrangement",
            "units_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "organization_id", "created_at", "updated_at"]
