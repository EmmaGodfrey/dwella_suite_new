from django.db import transaction
from django.db.models import Q
from django_filters import rest_framework as filters
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from apps.audit.services import record_event
from apps.common.property_scope import scoped_for_view
from apps.common.serializers import OrganizationScopedSerializer
from apps.common.viewsets import OrganizationScopedModelViewSet
from apps.leases.models import Lease

from .models import MonthlyCharge
from .monthly_charges import require_editable_schedule, save_charge


class MonthlyChargeSerializer(OrganizationScopedSerializer):
    lease = serializers.SlugRelatedField(slug_field="public_id", queryset=Lease.objects.none())
    lease_reference = serializers.CharField(source="lease.reference", read_only=True)

    def get_fields(self):
        fields = super().get_fields()
        fields["lease"].queryset = scoped_for_view(self.context.get("view"), Lease)
        return fields

    @transaction.atomic
    def create(self, validated_data):
        organization = validated_data.pop("organization")
        lease = validated_data.pop("lease")
        lease = Lease.objects.select_for_update().get(pk=lease.pk, organization=organization)
        return save_charge(lease, validated_data)

    @transaction.atomic
    def update(self, instance, validated_data):
        lease = Lease.objects.select_for_update().get(pk=instance.lease_id)
        if validated_data.pop("lease", lease).pk != lease.pk:
            raise ValidationError({"lease": ["A charge cannot move between leases."]})
        instance = MonthlyCharge.objects.select_for_update().get(pk=instance.pk)
        return save_charge(lease, validated_data, instance)

    class Meta:
        model = MonthlyCharge
        fields = [
            "id",
            "organization_id",
            "lease",
            "lease_reference",
            "name",
            "kind",
            "amount",
            "start_month",
            "end_month",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "organization_id", "created_at", "updated_at"]


class MonthlyChargeFilter(filters.FilterSet):
    active_on = filters.DateFilter(method="filter_active")

    def filter_active(self, queryset, name, value):
        return queryset.filter(start_month__lte=value).filter(
            Q(end_month__isnull=True) | Q(end_month__gte=value)
        )

    lease = filters.UUIDFilter(field_name="lease__public_id")
    property = filters.UUIDFilter(field_name="lease__unit__property__public_id")

    class Meta:
        model = MonthlyCharge
        fields = ["lease", "property", "kind"]


class MonthlyChargeViewSet(OrganizationScopedModelViewSet):
    serializer_class = MonthlyChargeSerializer
    queryset = MonthlyCharge.objects.select_related("lease__unit__property")
    filterset_class = MonthlyChargeFilter
    search_fields = ["name", "lease__reference"]
    ordering = ["start_month", "name", "public_id"]

    def perform_create(self, serializer):
        super().perform_create(serializer)
        record_event(
            self.request, "monthly_charge.created", serializer.instance, self.get_organization()
        )

    def perform_update(self, serializer):
        super().perform_update(serializer)
        record_event(
            self.request, "monthly_charge.updated", serializer.instance, self.get_organization()
        )

    def perform_destroy(self, instance):
        with transaction.atomic():
            lease = Lease.objects.select_for_update().get(pk=instance.lease_id)
            require_editable_schedule(lease)
            if instance.invoice_lines.exists():
                raise ValidationError("This charge has invoice history. Set an end month instead.")
            record_event(self.request, "monthly_charge.deleted", instance, self.get_organization())
            instance.delete()
