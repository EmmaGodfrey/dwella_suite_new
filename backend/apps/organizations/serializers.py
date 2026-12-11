from django.utils import timezone
from rest_framework import serializers

from apps.common.serializers import PublicIdModelSerializer

from .branding import validate_accent
from .models import Organization, OrganizationMembership
from .rental_profiles import PRESETS, resolve_profile, validate_profile


class OrganizationSerializer(PublicIdModelSerializer):
    rental_presets = serializers.SerializerMethodField()

    def get_rental_presets(self, obj) -> dict:
        return PRESETS

    rental_settings = serializers.SerializerMethodField()

    def get_rental_settings(self, obj) -> dict:
        from apps.tenants.details import rental_profile_payload

        return rental_profile_payload(obj)

    def validate_rental_profile(self, value):
        value = validate_profile(value)
        if self.instance and value.get("preset") in {"student", "boarding"}:
            from apps.properties.models import Property

            if (
                Property.objects.filter(organization=self.instance, property_type="land")
                .exclude(rental_profile__has_key="preset")
                .exists()
            ):
                raise serializers.ValidationError(
                    "A land property inherits these defaults. Give land its own property use "
                    "before choosing student accommodation or boarding house as the default."
                )
        return value

    def update(self, instance, validated_data):
        if "rental_profile" in validated_data:
            before = resolve_profile(instance)
            after = resolve_profile(workspace=validated_data["rental_profile"])
            if after["billing_address_required"] and not before["billing_address_required"]:
                validated_data["requirements_changed_at"] = timezone.now()
        return super().update(instance, validated_data)

    class Meta:
        model = Organization
        fields = [
            "id",
            "name",
            "display_name",
            "logo",
            "document_accent",
            "document_footer_note",
            "lease_signatory_name",
            "lease_signatory_title",
            "show_dwella_credit",
            "default_lease_signer",
            "email",
            "phone_number",
            "address",
            "town",
            "country",
            "currency",
            "timezone",
            "rental_profile",
            "rental_settings",
            "rental_presets",
            "is_active",
            "created_at",
            "updated_at",
        ]
        # The logo changes only through the sanitising /logo/ endpoint.
        read_only_fields = ["id", "logo", "created_at", "updated_at", "is_active"]

    def validate_document_accent(self, value):
        return validate_accent(value)

    def validate_document_footer_note(self, value):
        return value.strip()

    def validate_default_lease_signer(self, user):
        """Only an active workspace admin with an email may be the default signer."""
        if user is None:
            return None
        organization = self.instance
        ok = (
            user.is_active
            and user.email
            and not (user.is_staff or user.is_superuser)
            and OrganizationMembership.objects.filter(
                user=user,
                organization=organization,
                is_active=True,
                role=OrganizationMembership.Role.LANDLORD,
            ).exists()
        )
        if not ok:
            raise serializers.ValidationError("Choose an active property admin with an email.")
        return user


class OrganizationMembershipSerializer(PublicIdModelSerializer):
    user_email = serializers.EmailField(source="user.email", read_only=True)
    user_name = serializers.CharField(source="user.get_full_name", read_only=True)
    organization = OrganizationSerializer(read_only=True)

    class Meta:
        model = OrganizationMembership
        fields = [
            "id",
            "organization",
            "user_email",
            "user_name",
            "role",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["id", "organization", "user_email", "user_name", "created_at"]
