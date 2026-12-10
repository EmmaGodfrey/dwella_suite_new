from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from apps.common.serializers import OrganizationScopedSerializer
from apps.leases.models import Lease
from apps.leases.serializers import LeaseSummarySerializer, TenantLeaseSerializer
from apps.leases.services import create_lease
from apps.subscriptions.catalog import Resource
from apps.subscriptions.services import capacity_guard

from .details import missing_details, requirements_for
from .models import Tenant, TenantAccommodationDetails
from .phone import normalize_phone_number

# The lease a tenant row shows: the live one first, then one still being set up.
LEASE_PRIORITY = {Lease.Status.ACTIVE: 0, Lease.Status.PENDING_SIGNATURE: 1, Lease.Status.DRAFT: 2}


class TenantSerializer(OrganizationScopedSerializer):
    sponsor_name = serializers.CharField(
        source="accommodation_details.sponsor_name",
        required=False,
        allow_blank=True,
        max_length=180,
        default="",
    )
    sponsor_phone = serializers.CharField(
        source="accommodation_details.sponsor_phone",
        required=False,
        allow_blank=True,
        max_length=20,
        default="",
    )
    sponsor_relationship = serializers.CharField(
        source="accommodation_details.sponsor_relationship",
        required=False,
        allow_blank=True,
        max_length=80,
        default="",
    )
    institution = serializers.CharField(
        source="accommodation_details.institution",
        required=False,
        allow_blank=True,
        max_length=180,
        default="",
    )
    student_number = serializers.CharField(
        source="accommodation_details.student_number",
        required=False,
        allow_blank=True,
        max_length=80,
        default="",
    )
    requirements = serializers.SerializerMethodField()

    def get_requirements(self, obj) -> dict:
        return requirements_for(obj)

    def validate_sponsor_phone(self, value):
        if not value.strip():
            return ""
        phone = normalize_phone_number(value)
        if not phone:
            raise serializers.ValidationError("Enter a valid sponsor phone number.")
        return phone

    missing_details = serializers.SerializerMethodField()
    portal_access = serializers.SerializerMethodField()
    current_lease = serializers.SerializerMethodField()
    balance = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True, default=0)
    lease = TenantLeaseSerializer(write_only=True, required=False)

    class Meta:
        model = Tenant
        fields = [
            "id",
            "organization_id",
            "full_name",
            "sponsor_name",
            "sponsor_phone",
            "sponsor_relationship",
            "institution",
            "student_number",
            "requirements",
            "phone_number",
            "email",
            "national_id",
            "tenant_type",
            "identity_type",
            "identity_country",
            "billing_address",
            "company_registration",
            "representative_name",
            "representative_phone",
            "missing_details",
            "tpin",
            "status",
            "notes",
            "current_lease",
            "balance",
            "lease",
            "is_active",
            "created_at",
            "updated_at",
            "portal_access",
        ]
        read_only_fields = ["status", "is_active"]

    def validate_full_name(self, value):
        value = " ".join(value.split())
        if len(value) < 2:
            raise serializers.ValidationError("Enter the tenant's full name.")
        return value

    def get_portal_access(self, obj):
        if obj.user_id:
            return {"status": "linked", "expires_at": None}
        pending = next(
            (
                item
                for item in sorted(
                    obj.portal_invitations.all(), key=lambda item: item.created_at, reverse=True
                )
                if not item.accepted_at
                and not item.revoked_at
                and item.expires_at > timezone.now()
                and item.email == obj.email.strip().lower()
            ),
            None,
        )
        return {
            "status": "pending" if pending else "not_invited",
            "expires_at": pending.expires_at if pending else None,
        }

    def validate_phone_number(self, value):
        normalized = normalize_phone_number(value)
        if normalized is None:
            raise serializers.ValidationError(
                "Enter a valid phone number, for example 097 123 4567."
            )
        view = self.context.get("view")
        organization = view.get_organization() if view else None
        duplicates = Tenant.objects.for_organization(organization).filter(phone_number=normalized)
        if self.instance:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError("Another tenant already uses this phone number.")
        return normalized

    def validate_email(self, value):
        return value.strip().lower()

    def validate_identity_country(self, value):
        if len(value) != 2 or not value.isascii() or not value.isalpha():
            raise serializers.ValidationError("Use a two-letter country code, for example ZM.")
        return value.upper()

    def validate_representative_phone(self, value):
        if not value.strip():
            return ""
        phone = normalize_phone_number(value)
        if not phone:
            raise serializers.ValidationError("Enter a valid representative phone number.")
        return phone

    def get_missing_details(self, obj):
        return missing_details(obj)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        view = self.context.get("view")
        if view and getattr(view, "action", None) == "list":
            for key in (
                "national_id",
                "tpin",
                "company_registration",
                "sponsor_phone",
                "student_number",
            ):
                value = data.get(key, "")
                data[key] = f"••••{value[-4:]}" if value else ""
        return data

    def validate(self, attrs):
        if self.instance and "lease" in attrs:
            raise serializers.ValidationError(
                {"lease": ["Add a lease from the Leases page for an existing tenant."]}
            )
        return attrs

    def get_current_lease(self, obj):
        leases = [lease for lease in obj.leases.all() if lease.status in LEASE_PRIORITY]
        if not leases:
            return None
        lease = min(
            leases, key=lambda item: (LEASE_PRIORITY[item.status], -item.start_date.toordinal())
        )
        return LeaseSummarySerializer(lease).data

    @transaction.atomic
    def create(self, validated_data):
        lease_data = validated_data.pop("lease", None)
        details = validated_data.pop("accommodation_details", {})
        with capacity_guard(validated_data["organization"], Resource.TENANTS):
            tenant = super().create(validated_data)
            if any(details.values()):
                TenantAccommodationDetails.objects.create(tenant=tenant, **details)
            if lease_data:
                create_lease(organization=tenant.organization, tenant=tenant, **lease_data)
                tenant.refresh_from_db()
        return tenant

    @transaction.atomic
    def update(self, instance, validated_data):
        details = validated_data.pop("accommodation_details", None)
        instance = super().update(instance, validated_data)
        if details is not None and (
            any(details.values()) or getattr(instance, "accommodation_details", None) is not None
        ):
            TenantAccommodationDetails.objects.update_or_create(tenant=instance, defaults=details)
            # Clear a cached absent/older reverse relation before serialising the response.
            instance._state.fields_cache.pop("accommodation_details", None)
        return instance
