from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import SAFE_METHODS, IsAuthenticated
from rest_framework.response import Response

from apps.audit.services import record_event
from apps.common.permissions import CanManageOrganization, IsOrganizationMember
from apps.common.workspaces import resolve_workspace

from . import branding
from .models import Organization, OrganizationMembership
from .serializers import OrganizationMembershipSerializer, OrganizationSerializer


class OrganizationViewSet(viewsets.ModelViewSet):
    serializer_class = OrganizationSerializer
    permission_classes = [IsAuthenticated, IsOrganizationMember]
    lookup_field = "public_id"
    lookup_url_kwarg = "public_id"

    def get_permissions(self):
        permissions = [IsAuthenticated, IsOrganizationMember]
        if self.request.method not in SAFE_METHODS:
            permissions.append(CanManageOrganization)
        return [permission() for permission in permissions]

    def get_queryset(self):
        if self.request.user.is_staff or self.request.user.is_superuser:
            return Organization.objects.filter(pk=resolve_workspace(self.request).pk)
        queryset = Organization.objects.filter(
            memberships__user=self.request.user,
            memberships__is_active=True,
        ).distinct()
        if self.request.method not in SAFE_METHODS:
            queryset = queryset.filter(
                memberships__user=self.request.user,
                memberships__is_active=True,
                memberships__role=OrganizationMembership.Role.LANDLORD,
            )
        return queryset

    def perform_create(self, serializer):
        if self.request.user.is_staff or self.request.user.is_superuser:
            raise PermissionDenied("Create workspaces through the platform console.")
        organization = serializer.save()
        OrganizationMembership.objects.create(
            organization=organization,
            user=self.request.user,
            role=OrganizationMembership.Role.LANDLORD,
        )

    def perform_destroy(self, instance):
        if self.request.user.is_staff or self.request.user.is_superuser:
            raise PermissionDenied("Delete workspaces through the platform console.")
        instance.delete()

    def perform_update(self, serializer):
        profile_before = serializer.instance.rental_profile
        before = {
            key: getattr(serializer.instance, key)
            for key in serializer.validated_data
            if key.startswith(("document_", "lease_signatory_"))
            or key in {"show_dwella_credit", "default_lease_signer"}
        }
        organization = serializer.save()
        if profile_before != organization.rental_profile:
            record_event(
                self.request, "organization.rental_profile_changed", organization, organization
            )
        changed = sorted(key for key, old in before.items() if getattr(organization, key) != old)
        if changed:
            record_event(
                self.request,
                "organization.branding_changed",
                organization,
                organization,
                fields=changed,
            )

    @action(
        detail=True, methods=["post", "delete"], url_path="logo", parser_classes=[MultiPartParser]
    )
    def logo(self, request, public_id=None):
        organization = self.get_object()
        if request.method == "DELETE":
            branding.remove_logo(request, organization)
        else:
            branding.set_logo(request, organization, request.FILES.get("logo"))
        return Response(self.get_serializer(organization).data, status=status.HTTP_200_OK)


class OrganizationMembershipViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = OrganizationMembershipSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "public_id"
    lookup_url_kwarg = "public_id"

    def get_queryset(self):
        return (
            OrganizationMembership.objects.filter(user=self.request.user)
            .select_related("organization", "user")
            .order_by("organization__name")
        )
