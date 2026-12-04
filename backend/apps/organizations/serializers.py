from rest_framework import serializers

from apps.common.serializers import PublicIdModelSerializer

from .branding import validate_accent
from .models import Organization, OrganizationMembership


class OrganizationSerializer(PublicIdModelSerializer):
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
            "email",
            "phone_number",
            "address",
            "town",
            "country",
            "currency",
            "timezone",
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
