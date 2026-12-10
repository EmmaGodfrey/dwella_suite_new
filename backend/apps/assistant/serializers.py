from rest_framework import serializers

from apps.billing.serializers import InvoiceSerializer, RecordPaymentSerializer
from apps.leases.serializers import LeaseSerializer
from apps.maintenance.serializers import (
    MaintenanceRequestSerializer,
    MaintenanceUpdateSerializer,
    VendorSerializer,
)
from apps.properties.serializers import PropertySerializer, RoomGroupSerializer, UnitSerializer
from apps.tenants.serializers import TenantSerializer


class AssistantPropertySerializer(PropertySerializer):
    class Meta(PropertySerializer.Meta):
        fields = [name for name in PropertySerializer.Meta.fields if name != "cover_image"]


class AssistantUnitSerializer(UnitSerializer):
    pass


class AssistantRoomSerializer(RoomGroupSerializer):
    pass


class AssistantRoomLookupSerializer(serializers.Serializer):
    property = serializers.UUIDField()
    name = serializers.CharField(max_length=80, required=False)


class AssistantTenantSerializer(TenantSerializer):
    lease = None

    class Meta(TenantSerializer.Meta):
        fields = [name for name in TenantSerializer.Meta.fields if name != "lease"]


class AssistantDraftLeaseSerializer(LeaseSerializer):
    activate = None

    class Meta(LeaseSerializer.Meta):
        fields = [name for name in LeaseSerializer.Meta.fields if name != "activate"]

    def create(self, validated_data):
        validated_data["activate"] = False
        return super().create(validated_data)


class AssistantInvoiceSerializer(InvoiceSerializer):
    pass


class AssistantRecordPaymentSerializer(RecordPaymentSerializer):
    pass


class AssistantVendorSerializer(VendorSerializer):
    pass


class AssistantMaintenanceRequestSerializer(MaintenanceRequestSerializer):
    source = serializers.CharField(read_only=True)


class AssistantMaintenanceCommentSerializer(MaintenanceUpdateSerializer):
    pass


class AssistantImportPreviewSerializer(serializers.Serializer):
    csv = serializers.CharField(max_length=1_000_000, trim_whitespace=False)


class AssistantImportConfirmSerializer(serializers.Serializer):
    preview_token = serializers.RegexField(r"^[A-Za-z0-9_-]{43}$", max_length=43)
