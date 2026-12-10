import re
from decimal import Decimal, InvalidOperation

from django.db.models.functions import Lower, Trim
from rest_framework import serializers

from apps.properties.inventory import validate_arrangement
from apps.properties.models import Property, RoomGroup, Unit
from apps.subscriptions.catalog import Resource
from apps.tenants.models import Tenant, TenantAccommodationDetails
from apps.tenants.phone import normalize_phone_number

from .services import Importer


class AmountField(serializers.DecimalField):
    """Accepts spreadsheet money such as "K 3,500" or "3500.00"."""

    def to_internal_value(self, data):
        text = re.sub(r"[\s,]|^(zmw|k)", "", str(data).strip().lower())
        try:
            Decimal(text)
        except InvalidOperation:
            self.fail("invalid")
        return super().to_internal_value(text)


class UnitRow(serializers.Serializer):
    property = serializers.CharField(max_length=180)
    unit = serializers.CharField(max_length=80)
    rent_amount = AmountField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    bedrooms = serializers.IntegerField(min_value=0, max_value=50, required=False, default=0)
    bathrooms = serializers.DecimalField(
        max_digits=4,
        decimal_places=1,
        min_value=Decimal("0"),
        max_value=Decimal("50"),
        required=False,
        default=0,
    )
    notes = serializers.CharField(max_length=2000, required=False, default="")
    unit_kind = serializers.ChoiceField(
        choices=Unit.Kind.choices, required=False, default=Unit.Kind.UNSPECIFIED
    )
    room = serializers.CharField(max_length=80, required=False, default="", allow_blank=True)

    def validate(self, attrs):
        importer = self.context["importer"]
        name = attrs.pop("room")
        group = importer.rooms.get((attrs["property"].pk, name)) if name else None
        if name and group is None:
            raise serializers.ValidationError({"room": ["Create this room in the property first."]})
        validate_arrangement(
            property=attrs["property"], unit_kind=attrs["unit_kind"], room_group=group
        )
        attrs["room_group"] = group
        return attrs

    def validate_property(self, value):
        found = self.context["importer"].properties.get(value.casefold())
        if found is None:
            if self.context["importer"].restricted_scope:
                raise serializers.ValidationError(
                    "No assigned property is available with that name."
                )
            raise serializers.ValidationError(
                f'No property is called "{value}". Add it first or fix the name.'
            )
        return found


class UnitImporter(Importer):
    kind = "units"
    resource = Resource.UNITS
    noun = "unit"
    columns = (
        ("property", True, "Mutendere Court"),
        ("unit", True, "2A"),
        ("rent_amount", True, "3500"),
        ("bedrooms", False, "2"),
        ("bathrooms", False, "1"),
        ("notes", False, "Ground floor"),
        ("unit_kind", False, "flat"),
        ("room", False, ""),
    )
    aliases = {
        "property_name": "property",
        "unit_name": "unit",
        "name": "unit",
        "rent": "rent_amount",
        "monthly_rent": "rent_amount",
        "beds": "bedrooms",
        "baths": "bathrooms",
    }
    row_serializer = UnitRow

    def __init__(self, organization, *, allowed_property_ids=None):
        super().__init__(organization)
        self.properties = {}
        self.rooms = {}
        self.allowed_property_ids = (
            None if allowed_property_ids is None else set(allowed_property_ids)
        )
        self.restricted_scope = self.allowed_property_ids is not None

    def prepare(self, rows):
        self.properties = {}
        names = {
            row.get("property", "").strip().lower()
            for row in rows
            if len(row.get("property", "")) <= 180 and "\x00" not in row.get("property", "")
        }
        properties = Property.objects.for_organization(self.organization).filter(is_active=True)
        if self.allowed_property_ids is not None:
            properties = properties.filter(pk__in=self.allowed_property_ids)
        for item in properties.annotate(lookup=Lower(Trim("name"))).filter(lookup__in=names):
            key = item.name.strip().casefold()
            self.properties[key] = None if key in self.properties else item
        self.rooms = {
            (group.property_id, group.name): group
            for group in RoomGroup.objects.filter(
                property_id__in=[p.pk for p in self.properties.values() if p is not None],
                name__in={row.get("room", "").strip() for row in rows if row.get("room")},
                organization=self.organization,
            )
        }

    def key(self, data):
        return data["property"].pk, data["unit"].casefold()

    def prime(self, rows):
        names = (
            Unit.objects.filter(property__in={row["property"] for row in rows})
            .annotate(lookup=Lower("name"))
            .filter(lookup__in={row["unit"].lower() for row in rows})
        )
        self.known = {(pk, name.casefold()) for pk, name in names.values_list("property", "name")}
        self.whole_rooms = set(
            Unit.objects.filter(
                room_group_id__in=[row["room_group"].pk for row in rows if row["room_group"]],
                unit_kind=Unit.Kind.ROOM,
            ).values_list("room_group_id", flat=True)
        )

    def existing(self, data):
        if self.key(data) in self.known:
            return f"{data['property'].name} already has a unit called {data['unit']}."
        group = data["room_group"]
        if group and data["unit_kind"] == Unit.Kind.ROOM:
            if group.pk in self.whole_rooms:
                return "This whole room already has a unit or appears earlier in the file."
            self.whole_rooms.add(group.pk)
        return None

    def match_signature(self, data):
        # Bind grouped rows to the exact room, not a newly recreated same-name room.
        group = data["room_group"]
        return str(group.public_id) if group else None

    def label(self, data):
        return f"{data['property'].name} · {data['unit']}"

    def create(self, data):
        return Unit.objects.create(
            organization=self.organization,
            property=data["property"],
            name=data["unit"],
            rent_amount=data["rent_amount"],
            bedrooms=data["bedrooms"],
            bathrooms=data["bathrooms"],
            notes=data["notes"],
            unit_kind=data["unit_kind"],
            room_group=data["room_group"],
        )

    def create_many(self, results):
        # Capacity guards already hold the workspace. Serialize with property
        # archive/room deletion and normal unit creation, using sorted locks.
        properties = {item["data"]["property"].pk for item in results}
        locked = list(
            Property.objects.select_for_update()
            .filter(pk__in=properties)
            .order_by("pk")
            .only("pk", "is_active")
        )
        if len(locked) != len(properties) or any(not prop.is_active for prop in locked):
            raise serializers.ValidationError("A property changed. Review the file again.")
        groups = {item["data"]["room_group"].pk for item in results if item["data"]["room_group"]}
        actual = {group.pk: group for group in RoomGroup.objects.filter(pk__in=groups)}
        held = set(
            Unit.objects.filter(room_group_id__in=groups, unit_kind=Unit.Kind.ROOM).values_list(
                "room_group_id", flat=True
            )
        )
        for item in results:
            data = item["data"]
            group = data["room_group"]
            if group and group.pk not in actual:
                raise serializers.ValidationError("A room changed. Review the file again.")
            validate_arrangement(
                property=data["property"],
                unit_kind=data["unit_kind"],
                room_group=actual[group.pk] if group else None,
                occupied=bool(group and group.pk in held),
            )
            if group and data["unit_kind"] == Unit.Kind.ROOM:
                held.add(group.pk)
        return Unit.objects.bulk_create(
            [
                Unit(
                    organization=self.organization,
                    property=item["data"]["property"],
                    name=item["data"]["unit"],
                    rent_amount=item["data"]["rent_amount"],
                    bedrooms=item["data"]["bedrooms"],
                    bathrooms=item["data"]["bathrooms"],
                    notes=item["data"]["notes"],
                    unit_kind=item["data"]["unit_kind"],
                    room_group=item["data"]["room_group"],
                )
                for item in results
            ],
            batch_size=100,
        )


class PropertyRow(serializers.Serializer):
    name = serializers.CharField(max_length=180)
    property_type = serializers.ChoiceField(choices=Property.PropertyType.choices)
    management_status = serializers.ChoiceField(
        choices=(
            (Property.ManagementStatus.MANAGED, "Managed"),
            (Property.ManagementStatus.PROSPECT, "Prospect"),
        ),
        required=False,
        default=Property.ManagementStatus.MANAGED,
    )
    address = serializers.CharField(max_length=2000)
    town = serializers.CharField(max_length=120, required=False, default="")
    province = serializers.CharField(max_length=120, required=False, default="")
    description = serializers.CharField(max_length=2000, required=False, default="")

    def validate_name(self, value):
        value = " ".join(value.split())
        if not value:
            raise serializers.ValidationError("Enter a property name.")
        return value


class PropertyImporter(Importer):
    kind = "properties"
    resource = Resource.PROPERTIES
    noun = "property"
    columns = (
        ("name", True, "Mutendere Court"),
        ("property_type", True, "apartment"),
        ("management_status", False, "managed"),
        ("address", True, "Plot 1, Mutendere, Lusaka"),
        ("town", False, "Lusaka"),
        ("province", False, "Lusaka Province"),
        ("description", False, "Two-storey apartment building"),
    )
    aliases = {
        "property_name": "name",
        "type": "property_type",
        "status": "management_status",
        "city": "town",
    }
    row_serializer = PropertyRow

    def prepare(self, rows):
        names = {
            " ".join(row.get("name", "").split()).casefold()
            for row in rows
            if len(row.get("name", "")) <= 180 and "\x00" not in row.get("name", "")
        }
        self.known = set(
            Property.objects.for_organization(self.organization)
            .annotate(lookup=Lower(Trim("name")))
            .filter(lookup__in=names)
            .values_list("lookup", flat=True)
        )

    def key(self, data):
        return data["name"].casefold()

    def prime(self, rows):
        pass

    def existing(self, data):
        if self.key(data) in self.known:
            return "A property with this name is already on file."
        return None

    def label(self, data):
        return data["name"]

    def create(self, data):
        return Property.objects.create(organization=self.organization, **data)

    def create_many(self, results):
        return Property.objects.bulk_create(
            [Property(organization=self.organization, **item["data"]) for item in results],
            batch_size=100,
        )


class TenantRow(serializers.Serializer):
    sponsor_name = serializers.CharField(max_length=180, required=False, default="")
    sponsor_phone = serializers.CharField(max_length=40, required=False, default="")
    sponsor_relationship = serializers.CharField(max_length=80, required=False, default="")
    institution = serializers.CharField(max_length=180, required=False, default="")
    student_number = serializers.CharField(max_length=80, required=False, default="")

    def validate_sponsor_phone(self, value):
        return self.validate_phone_number(value) if value else ""

    tenant_type = serializers.ChoiceField(choices=Tenant.TenantType.choices, default="individual")
    identity_type = serializers.ChoiceField(choices=Tenant.IdentityType.choices, default="nrc")
    identity_country = serializers.RegexField(r"^[A-Za-z]{2}$", default="ZM")
    billing_address = serializers.CharField(max_length=1000, required=False, default="")
    company_registration = serializers.CharField(max_length=80, required=False, default="")
    representative_name = serializers.CharField(max_length=180, required=False, default="")
    representative_phone = serializers.CharField(max_length=40, required=False, default="")
    full_name = serializers.CharField(max_length=180)
    phone_number = serializers.CharField(max_length=40)
    email = serializers.EmailField(required=False, default="")
    national_id = serializers.CharField(max_length=40, required=False, default="")
    tpin = serializers.RegexField(
        r"^[0-9]{10}$",
        required=False,
        default="",
        error_messages={"invalid": "A TPIN is 10 digits."},
    )
    notes = serializers.CharField(max_length=2000, required=False, default="")

    def validate_full_name(self, value):
        value = " ".join(value.split())
        if len(value) < 2:
            raise serializers.ValidationError("Enter the tenant's full name.")
        return value

    def validate_phone_number(self, value):
        phone = normalize_phone_number(value)
        if phone is None:
            raise serializers.ValidationError(
                "Enter a valid phone number, for example 097 123 4567."
            )
        return phone

    def validate_email(self, value):
        return value.strip().lower()

    def validate_identity_country(self, value):
        return value.upper()

    def validate_representative_phone(self, value):
        if not value:
            return ""
        return self.validate_phone_number(value)


class TenantImporter(Importer):
    kind = "tenants"
    resource = Resource.TENANTS
    noun = "tenant"
    columns = (
        ("full_name", True, "Mwila Banda"),
        ("phone_number", True, "0971234567"),
        ("email", False, "mwila@example.com"),
        ("national_id", False, "123456/10/1"),
        ("tpin", False, ""),
        ("notes", False, ""),
        ("tenant_type", False, "individual"),
        ("identity_type", False, "nrc"),
        ("identity_country", False, "ZM"),
        ("billing_address", False, "Plot 1, Lusaka"),
        ("company_registration", False, ""),
        ("representative_name", False, ""),
        ("representative_phone", False, ""),
        ("sponsor_name", False, ""),
        ("sponsor_phone", False, ""),
        ("sponsor_relationship", False, ""),
        ("institution", False, ""),
        ("student_number", False, ""),
    )
    aliases = {
        "name": "full_name",
        "tenant": "full_name",
        "tenant_name": "full_name",
        "phone": "phone_number",
        "mobile": "phone_number",
        "nrc": "national_id",
        "email_address": "email",
    }
    row_serializer = TenantRow

    def __init__(self, organization, *, created_by=None):
        super().__init__(organization)
        self.created_by = created_by

    def key(self, data):
        return data["phone_number"]

    def prime(self, rows):
        # Archived tenants count: the phone number stays unique in the workspace.
        self.known = set(
            Tenant.objects.filter(
                organization=self.organization,
                phone_number__in={row["phone_number"] for row in rows},
            ).values_list("phone_number", flat=True)
        )

    def existing(self, data):
        if data["phone_number"] in self.known:
            return "A tenant with this phone number is already on file."
        return None

    def label(self, data):
        return data["full_name"]

    def row_missing_details(self, data):
        from apps.tenants.details import missing_details

        return missing_details(data, organization=self.organization)

    def create(self, data):
        return self.create_many([{"data": data}])[0]

    def create_many(self, results):
        detail_keys = {
            "sponsor_name",
            "sponsor_phone",
            "sponsor_relationship",
            "institution",
            "student_number",
        }
        tenants = Tenant.objects.bulk_create(
            [
                Tenant(
                    organization=self.organization,
                    created_by=self.created_by,
                    **{key: value for key, value in item["data"].items() if key not in detail_keys},
                )
                for item in results
            ],
            batch_size=100,
        )
        TenantAccommodationDetails.objects.bulk_create(
            [
                TenantAccommodationDetails(
                    tenant=tenant, **{key: item["data"].get(key, "") for key in detail_keys}
                )
                for tenant, item in zip(tenants, results, strict=True)
                if any(item["data"].get(key) for key in detail_keys)
            ],
            batch_size=100,
        )
        return tenants
