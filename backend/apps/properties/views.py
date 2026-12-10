from decimal import Decimal

from django.db.models import Avg, Case, CharField, Count, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django_filters import rest_framework as filters
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.services import record_event
from apps.common.permissions import CanViewPortfolio, IsPlatformAdmin, get_user_access
from apps.common.property_scope import property_scope
from apps.common.viewsets import OrganizationScopedModelViewSet
from apps.common.workspaces import resolve_workspace
from apps.imports.importers import UnitImporter
from apps.imports.views import ImportActionsMixin
from apps.maintenance.models import MaintenanceRequest
from apps.organizations.models import Organization, OrganizationMembership

from . import services
from .models import Property, RoomGroup, Unit
from .serializers import PropertySerializer, RoomGroupSerializer, UnitSerializer


class Conflict(APIException):
    status_code = 409
    default_code = "conflict"


class ArchiveActionsMixin:
    """Delete only when empty; otherwise archive. Admins only (see admin_only_actions)."""

    archive_kind = "property"
    admin_only_actions = frozenset({"destroy", "archive", "restore"})
    delete_service = staticmethod(lambda obj: None)
    archive_service = staticmethod(lambda obj: None)
    restore_service = staticmethod(lambda obj: None)
    connections_service = staticmethod(lambda obj: {})

    def get_queryset(self):
        queryset = super().get_queryset()
        # Archived records stay out of lists unless asked for; history views fetch them by id.
        params = self.request.query_params
        hide = "is_active" not in params and params.get("include_archived") != "true"
        if self.action == "list" and hide:
            queryset = queryset.filter(is_active=True)
        return queryset

    def _refused(self, refusal):
        raise Conflict(
            {"detail": refusal.message, "code": refusal.code, "connections": refusal.counts}
        )

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        name, organization = str(instance), instance.organization
        try:
            counts = type(self).delete_service(instance)
        except services.NotAllowed as refusal:
            self._refused(refusal)
        record_event(
            request,
            f"{self.archive_kind}.deleted",
            None,
            organization,
            name=name,
            **{f"had_{key}": value for key, value in counts.items()},
        )
        return Response(status=204)

    @action(detail=True, methods=["get"])
    def connections(self, request, public_id=None):
        counts = type(self).connections_service(self.get_object())
        history = counts["leases"] or counts["invoices"] or counts["repairs"]
        return Response(
            {**counts, "can_delete": not history, "can_archive": not counts["open_leases"]}
        )

    @action(detail=True, methods=["post"])
    def archive(self, request, public_id=None):
        try:
            instance = type(self).archive_service(self.get_object())
        except services.NotAllowed as refusal:
            self._refused(refusal)
        record_event(request, f"{self.archive_kind}.archived", instance, instance.organization)
        return Response(self.get_serializer(self.get_queryset().get(pk=instance.pk)).data)

    @action(detail=True, methods=["post"])
    def restore(self, request, public_id=None):
        try:
            instance = type(self).restore_service(self.get_object())
        except services.NotAllowed as refusal:
            self._refused(refusal)
        record_event(request, f"{self.archive_kind}.restored", instance, instance.organization)
        return Response(self.get_serializer(self.get_queryset().get(pk=instance.pk)).data)


def decimal_to_float(value):
    return float(value or Decimal("0"))


def percentage(part, whole):
    if not whole:
        return 0
    return round((part / whole) * 100, 1)


class PropertyDashboardSummaryView(APIView):
    permission_classes = [CanViewPortfolio]

    def get_permissions(self):
        # Keep the shipped Administration page working until the platform UI ships.
        # A supplied workspace still requires an explicit valid support session.
        user = self.request.user
        if (
            user.is_authenticated
            and (user.is_staff or user.is_superuser)
            and "X-Dwella-Workspace" not in self.request.headers
        ):
            return [IsPlatformAdmin()]
        return super().get_permissions()

    def get_organization(self):
        return resolve_workspace(self.request, required=False)

    def get(self, request):
        access = get_user_access(request.user, request)
        organization = self.get_organization()
        if organization is None:
            # Aggregate platform figures only; individual records require support access.
            properties = Property.objects.all()
            units = Unit.objects.all()
            organization_data = {
                "id": None,
                "name": "Dwella Suite",
                "display_name": "Platform overview",
            }
            platform_data = {
                "organizations": Organization.objects.count(),
                "landlords": OrganizationMembership.objects.filter(is_active=True, role="landlord")
                .values("user_id")
                .distinct()
                .count(),
            }
        else:
            scope = property_scope(request)
            properties = scope.filter(Property.objects.for_organization(organization))
            units = scope.filter(Unit.objects.for_organization(organization)).select_related(
                "property"
            )
            organization_data = {
                "id": str(organization.public_id),
                "name": organization.name,
                "display_name": organization.display_name,
            }
            platform_data = None

        property_totals = properties.aggregate(
            total=Count("id"),
            active=Count("id", filter=Q(is_active=True)),
        )
        property_total = property_totals["total"]

        # Operational vacancy and rent potential exclude archived stock. Historical
        # invoices, payments and receivables remain in their financial reports.
        units = units.filter(is_active=True, property__is_active=True)
        rent_totals = units.aggregate(
            total_units=Count("id"),
            monthly_rent_roll=Coalesce(Sum("rent_amount"), Decimal("0")),
            occupied_rent_roll=Coalesce(
                Sum("rent_amount", filter=Q(occupancy_status=Unit.OccupancyStatus.OCCUPIED)),
                Decimal("0"),
            ),
            average_unit_rent=Coalesce(Avg("rent_amount"), Decimal("0")),
        )
        unit_total = rent_totals["total_units"]

        property_status_counts = {
            item["effective_status"]: item["total"]
            for item in properties.annotate(
                effective_status=Case(
                    When(is_active=False, then=Value(Property.ManagementStatus.ARCHIVED)),
                    default=F("management_status"),
                    output_field=CharField(),
                )
            )
            .values("effective_status")
            .annotate(total=Count("id"))
        }
        property_type_counts = {
            item["property_type"]: item["total"]
            for item in properties.values("property_type").annotate(total=Count("id"))
        }
        unit_status_counts = {
            item["occupancy_status"]: item["total"]
            for item in units.values("occupancy_status").annotate(total=Count("id"))
        }
        occupied_units = unit_status_counts.get(Unit.OccupancyStatus.OCCUPIED, 0)
        repairs = MaintenanceRequest.objects.filter(
            is_active=True,
            status__in=MaintenanceRequest.OPEN_STATUSES,
        )
        if organization is not None:
            repairs = scope.filter(repairs.filter(organization=organization))
        repair_totals = repairs.aggregate(
            open=Count("pk"),
            urgent=Count("pk", filter=Q(priority=MaintenanceRequest.Priority.URGENT)),
            unassigned=Count("pk", filter=Q(vendor__isnull=True)),
        )
        vacant_units = unit_status_counts.get(Unit.OccupancyStatus.VACANT, 0)
        maintenance_units = unit_status_counts.get(Unit.OccupancyStatus.MAINTENANCE, 0)
        reserved_units = unit_status_counts.get(Unit.OccupancyStatus.RESERVED, 0)

        recent_properties = [
            {
                "id": str(property_obj.public_id),
                "name": property_obj.name,
                "property_type": property_obj.property_type,
                "management_status": property_obj.management_status,
                "town": property_obj.town,
                "address": property_obj.address,
                "units_count": property_obj.units_count,
                "occupied_units": property_obj.occupied_units,
                "organization_name": property_obj.organization.display_name
                or property_obj.organization.name,
                "cover_image": request.build_absolute_uri(property_obj.cover_image.url)
                if property_obj.cover_image
                else None,
            }
            for property_obj in (properties if organization else properties.none())
            .filter(is_active=True)
            .annotate(
                units_count=Count("units", filter=Q(units__is_active=True)),
                occupied_units=Count(
                    "units",
                    filter=Q(
                        units__is_active=True, units__occupancy_status=Unit.OccupancyStatus.OCCUPIED
                    ),
                ),
            )
            .select_related("organization")
            .order_by("-created_at")[:5]
        ]

        towns = sorted(
            (properties if organization else properties.none())
            .exclude(town="")
            .order_by()
            .values_list("town", flat=True)
            .distinct()
        )

        top_units = [
            {
                "id": str(unit.public_id),
                "name": unit.name,
                "property_name": unit.property.name,
                "occupancy_status": unit.occupancy_status,
                "rent_amount": decimal_to_float(unit.rent_amount),
            }
            for unit in (units if organization else units.none()).order_by("-rent_amount")[:5]
        ]

        return Response(
            {
                "access": access,
                "organization": organization_data,
                "platform": platform_data,
                "repairs": repair_totals,
                "properties": {
                    "total": property_total,
                    "active": property_totals["active"],
                    "managed": property_status_counts.get(Property.ManagementStatus.MANAGED, 0),
                    "prospect": property_status_counts.get(Property.ManagementStatus.PROSPECT, 0),
                    "archived": property_status_counts.get(Property.ManagementStatus.ARCHIVED, 0),
                    "by_status": [
                        {
                            "key": key,
                            "label": label,
                            "count": property_status_counts.get(key, 0),
                        }
                        for key, label in Property.ManagementStatus.choices
                    ],
                    "by_type": [
                        {
                            "key": key,
                            "label": label,
                            "count": property_type_counts.get(key, 0),
                        }
                        for key, label in Property.PropertyType.choices
                    ],
                },
                "units": {
                    "total": unit_total,
                    "occupied": occupied_units,
                    "vacant": vacant_units,
                    "maintenance": maintenance_units,
                    "reserved": reserved_units,
                    "occupancy_rate": percentage(occupied_units, unit_total),
                    "by_status": [
                        {
                            "key": key,
                            "label": label,
                            "count": unit_status_counts.get(key, 0),
                            "percentage": percentage(unit_status_counts.get(key, 0), unit_total),
                        }
                        for key, label in Unit.OccupancyStatus.choices
                    ],
                },
                "finance": {
                    "monthly_rent_roll": decimal_to_float(rent_totals["monthly_rent_roll"]),
                    "occupied_rent_roll": decimal_to_float(rent_totals["occupied_rent_roll"]),
                    "vacancy_loss": decimal_to_float(
                        rent_totals["monthly_rent_roll"] - rent_totals["occupied_rent_roll"]
                    ),
                    "average_unit_rent": decimal_to_float(rent_totals["average_unit_rent"]),
                },
                "portfolio": {
                    "towns_count": len(towns),
                    "towns": towns,
                    "average_units_per_property": round(unit_total / property_total, 1)
                    if property_total
                    else 0,
                },
                "recent_properties": recent_properties,
                "top_units": top_units,
            }
        )


LIVE_UNITS = Q(units__is_active=True) | Q(is_active=False)


class PropertyViewSet(ArchiveActionsMixin, OrganizationScopedModelViewSet):
    def perform_update(self, serializer):
        before = serializer.instance.rental_profile
        super().perform_update(serializer)
        if before != serializer.instance.rental_profile:
            record_event(
                self.request,
                "property.rental_profile_changed",
                serializer.instance,
                self.get_organization(),
            )

    serializer_class = PropertySerializer
    # Admins add, archive and remove properties; a manager works on the ones assigned.
    archive_kind = "property"
    admin_only_actions = frozenset({"create", "destroy", "archive", "restore"})
    delete_service = staticmethod(services.delete_property)
    archive_service = staticmethod(services.archive_property)
    restore_service = staticmethod(services.restore_property)
    connections_service = staticmethod(services.property_connections)
    # Counts and rent cover the units still in use; an archived property shows all of its
    # units (they were archived with it), so its page does not read as empty.
    queryset = Property.objects.annotate(
        units_count=Count("units", filter=LIVE_UNITS),
        occupied_units=Count("units", filter=LIVE_UNITS & Q(units__occupancy_status="occupied")),
        vacant_units=Count("units", filter=LIVE_UNITS & Q(units__occupancy_status="vacant")),
        maintenance_units=Count(
            "units", filter=LIVE_UNITS & Q(units__occupancy_status="maintenance")
        ),
        reserved_units=Count("units", filter=LIVE_UNITS & Q(units__occupancy_status="reserved")),
        monthly_rent=Coalesce(Sum("units__rent_amount", filter=LIVE_UNITS), Decimal("0")),
        occupied_rent=Coalesce(
            Sum(
                "units__rent_amount",
                filter=LIVE_UNITS & Q(units__occupancy_status="occupied"),
            ),
            Decimal("0"),
        ),
    )
    ordering = ["name", "public_id"]
    filterset_fields = ["property_type", "management_status", "town", "is_active"]
    search_fields = ["name", "address", "town", "province"]
    ordering_fields = ["name", "created_at", "management_status"]


class UnitFilter(filters.FilterSet):
    property = filters.UUIDFilter(field_name="property__public_id")
    room_group = filters.UUIDFilter(field_name="room_group__public_id")
    # Units a new lease can be written for: vacant, and not already held by a
    # draft or unsigned lease (those leave the unit "vacant" until they start).
    available = filters.BooleanFilter(method="filter_available")

    class Meta:
        model = Unit
        fields = [
            "property",
            "room_group",
            "unit_kind",
            "occupancy_status",
            "is_active",
            "available",
        ]

    def filter_available(self, queryset, name, value):
        from apps.leases.models import Lease

        held = Q(leases__status__in=Lease.OPEN_STATUSES)
        if value:
            vacant = Unit.OccupancyStatus.VACANT
            return queryset.filter(
                occupancy_status=vacant, is_active=True, property__is_active=True
            ).exclude(held)
        return queryset.filter(held | ~Q(occupancy_status=Unit.OccupancyStatus.VACANT)).distinct()


class UnitViewSet(ArchiveActionsMixin, ImportActionsMixin, OrganizationScopedModelViewSet):
    serializer_class = UnitSerializer
    archive_kind = "unit"
    delete_service = staticmethod(services.delete_unit)
    archive_service = staticmethod(services.archive_unit)
    restore_service = staticmethod(services.restore_unit)
    connections_service = staticmethod(services.unit_connections)
    importer_class = UnitImporter
    queryset = Unit.objects.select_related("property", "room_group")
    filterset_class = UnitFilter
    search_fields = ["name", "property__name"]
    ordering_fields = ["name", "rent_amount", "created_at"]


class RoomGroupFilter(filters.FilterSet):
    property = filters.UUIDFilter(field_name="property__public_id")

    class Meta:
        model = RoomGroup
        fields = ["property", "arrangement"]


class RoomGroupViewSet(OrganizationScopedModelViewSet):
    @action(detail=True, methods=["post"], url_path="add-beds")
    def add_beds(self, request, public_id=None):
        from .beds import AddBedsSerializer, add_beds

        room = self.get_object()
        form = AddBedsSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        result = add_beds(room, form.validated_data)
        if result["created"]:
            record_event(request, "room.beds_added", room, room.organization, count=result["count"])
        return Response(result, status=201 if result["created"] else 200)

    ordering = ["name", "public_id"]
    serializer_class = RoomGroupSerializer
    queryset = RoomGroup.objects.select_related("property").annotate(units_count=Count("units"))
    filterset_class = RoomGroupFilter
    search_fields = ["name", "property__name"]
    ordering_fields = ["name", "created_at"]

    def perform_create(self, serializer):
        super().perform_create(serializer)
        record_event(self.request, "room.created", serializer.instance, self.get_organization())

    def perform_update(self, serializer):
        super().perform_update(serializer)
        record_event(self.request, "room.updated", serializer.instance, self.get_organization())

    def perform_destroy(self, instance):
        from django.db import transaction

        with transaction.atomic():
            services.lock_workspace(instance.organization_id)
            services.lock_property(instance.property_id)
            if instance.units.exists():
                raise ValidationError("This room still has units, including archived units.")
            record_event(self.request, "room.deleted", instance, self.get_organization())
            instance.delete()
