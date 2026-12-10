"""Scoped long-stay actions. Contacts are records, never sponsor accounts."""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response

from apps.billing.models import MonthlyCharge
from apps.billing.monthly_charge_api import MonthlyChargeSerializer
from apps.common.property_scope import require_property_admin, scoped_object
from apps.leases.models import Lease
from apps.organizations.serializers import OrganizationSerializer
from apps.properties.beds import AddBedsSerializer, add_beds
from apps.properties.models import Property, RoomGroup
from apps.properties.serializers import PropertySerializer
from apps.tenants.models import Tenant
from apps.tenants.serializers import TenantSerializer

from .views import ACTION_AUTH, ACTION_EXTENSION, IDEMPOTENCY_PARAMETER, HandyActionView


def action_schema(name, summary, request, response=dict):
    return extend_schema(
        operation_id=f"assistant_{name}",
        summary=summary,
        request=request,
        responses={200: response, 201: response},
        parameters=[IDEMPOTENCY_PARAMETER],
        tags=["Assistant actions"],
        extensions=ACTION_EXTENSION,
        auth=ACTION_AUTH,
    )


class PropertyRentalSettingsSerializer(PropertySerializer):
    class Meta(PropertySerializer.Meta):
        fields = ["id", "rental_profile", "rental_settings", "monthly_charge_defaults"]


class WorkspaceRentalSettingsSerializer(OrganizationSerializer):
    class Meta(OrganizationSerializer.Meta):
        fields = ["id", "rental_profile", "rental_settings", "rental_presets"]


class AccommodationSerializer(TenantSerializer):
    class Meta(TenantSerializer.Meta):
        fields = [
            "id",
            "sponsor_name",
            "sponsor_phone",
            "sponsor_relationship",
            "institution",
            "student_number",
        ]


class AccommodationLookupSerializer(serializers.Serializer):
    tenant = serializers.UUIDField()


class LookupAccommodation(HandyActionView):
    @action_schema(
        "lookup_tenant_accommodation",
        "Read optional accommodation contacts for one scoped tenant",
        AccommodationLookupSerializer,
        AccommodationSerializer,
    )
    def post(self, request):
        data = self.validated(AccommodationLookupSerializer).validated_data
        obj = scoped_object(
            request,
            Tenant.objects.select_related("accommodation_details"),
            public_id=data["tenant"],
        )
        return Response(
            AccommodationSerializer(obj, context=self.serializer_context()).data,
            headers={"Cache-Control": "private, no-store"},
        )


class RentalSettingsLookupSerializer(serializers.Serializer):
    property = serializers.UUIDField(required=False)


class LookupRentalSettings(HandyActionView):
    @action_schema(
        "lookup_rental_settings",
        "Read workspace defaults or one property's resolved rental settings",
        RentalSettingsLookupSerializer,
    )
    def post(self, request):
        data = self.validated(RentalSettingsLookupSerializer).validated_data
        if data.get("property"):
            obj = scoped_object(
                request, Property.objects.select_related("organization"), public_id=data["property"]
            )
            result = PropertyRentalSettingsSerializer(obj, context=self.serializer_context()).data
        else:
            result = WorkspaceRentalSettingsSerializer(self.get_organization()).data
        return Response(result, headers={"Cache-Control": "private, no-store"})


class UpdateWorkspaceRentalSettings(HandyActionView):
    @action_schema(
        "update_workspace_rental_settings",
        "Update approved workspace rental defaults (admin only)",
        WorkspaceRentalSettingsSerializer,
    )
    def post(self, request):
        require_property_admin(request)  # Also before an idempotent replay.

        def update():
            obj = self.get_organization()
            serializer = WorkspaceRentalSettingsSerializer(
                obj, data=request.data, partial=True, context=self.serializer_context()
            )
            serializer.is_valid(raise_exception=True)
            saved = serializer.save()
            return serializer.data, saved, []

        return self.execute("organization.rental_profile_changed", update)


class UpdatePropertyRentalSettings(HandyActionView):
    @action_schema(
        "update_property_rental_settings",
        "Update approved property rental settings or monthly defaults for new leases",
        PropertyRentalSettingsSerializer,
    )
    def post(self, request, public_id):
        obj = scoped_object(
            request, Property.objects.select_related("organization"), public_id=public_id
        )
        if "rental_profile" in request.data:
            require_property_admin(request)

        def update():
            serializer = PropertyRentalSettingsSerializer(
                obj, data=request.data, partial=True, context=self.serializer_context()
            )
            serializer.is_valid(raise_exception=True)
            return self._save(serializer)

        return self.execute("property.rental_settings_changed", update)

    def _save(self, serializer):
        saved = serializer.save()
        return serializer.data, saved


class UpdateAccommodation(HandyActionView):
    @action_schema(
        "update_tenant_accommodation",
        "Record optional student and sponsor contact details; grants no sponsor access",
        AccommodationSerializer,
    )
    def post(self, request, public_id):
        obj = scoped_object(
            request, Tenant.objects.select_related("accommodation_details"), public_id=public_id
        )

        def update():
            serializer = AccommodationSerializer(
                obj, data=request.data, partial=True, context=self.serializer_context()
            )
            serializer.is_valid(raise_exception=True)
            saved = serializer.save()
            return serializer.data, saved

        return self.execute("tenant.accommodation_changed", update)


class AddRoomBeds(HandyActionView):
    @action_schema(
        "add_room_beds",
        "Preview bed spaces; confirm only after showing names, rent and unit count",
        AddBedsSerializer,
    )
    def post(self, request, public_id):
        obj = scoped_object(
            request,
            RoomGroup.objects.select_related("organization", "property"),
            public_id=public_id,
        )
        data = self.validated(AddBedsSerializer).validated_data
        if not data["confirm"]:
            return Response(add_beds(obj, data))
        return self.execute("room.beds_added", lambda: (add_beds(obj, data), obj))


class CreateMonthlyCharge(HandyActionView):
    @action_schema(
        "create_monthly_charge",
        "Add an approved fixed monthly extra to a scoped lease; issued invoices stay unchanged",
        MonthlyChargeSerializer,
        MonthlyChargeSerializer,
    )
    def post(self, request):
        return self.create_resource("monthly_charge.created", MonthlyChargeSerializer)


class UpdateMonthlyCharge(HandyActionView):
    @action_schema(
        "update_monthly_charge",
        "Change a monthly extra from a future uninvoiced month or set its final month",
        MonthlyChargeSerializer,
        MonthlyChargeSerializer,
    )
    def post(self, request, public_id):
        obj = scoped_object(
            request,
            MonthlyCharge.objects.select_related("lease__unit__property"),
            public_id=public_id,
        )

        def update():
            serializer = MonthlyChargeSerializer(
                obj, data=request.data, partial=True, context=self.serializer_context()
            )
            serializer.is_valid(raise_exception=True)
            saved = serializer.save()
            return MonthlyChargeSerializer(saved, context=self.serializer_context()).data, saved

        return self.execute("monthly_charge.updated", update)


class ChargeLookupSerializer(serializers.Serializer):
    lease = serializers.UUIDField()
    name = serializers.CharField(max_length=120, required=False)


class LookupMonthlyCharges(HandyActionView):
    @action_schema(
        "lookup_monthly_charges",
        "Read up to 50 monthly charge versions for one scoped lease",
        ChargeLookupSerializer,
    )
    def post(self, request):
        data = self.validated(ChargeLookupSerializer).validated_data
        lease = scoped_object(
            request, Lease.objects.select_related("unit__property"), public_id=data["lease"]
        )
        query = MonthlyCharge.objects.filter(lease=lease).select_related("lease")
        if data.get("name"):
            query = query.filter(name__iexact=data["name"])
        rows = list(query.order_by("-start_month", "name", "pk")[:51])
        return Response(
            {
                "charges": MonthlyChargeSerializer(
                    rows[:50], many=True, context=self.serializer_context()
                ).data,
                "has_more": len(rows) > 50,
            },
            headers={"Cache-Control": "private, no-store"},
        )
