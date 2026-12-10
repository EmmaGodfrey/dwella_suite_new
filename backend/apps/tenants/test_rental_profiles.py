from datetime import date

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.exceptions import ValidationError

from apps.leases.models import Lease
from apps.organizations.models import OrganizationMembership, PropertyAssignment
from apps.properties import test_inventory
from apps.properties.models import Unit

from .details import document_billing_address, missing_details, require_document_details
from .models import Tenant, TenantAccommodationDetails

inventory = test_inventory.inventory


def tenant(org, phone="+260971234567", **kwargs):
    return Tenant.objects.create(
        organization=org,
        full_name="Student Tenant",
        phone_number=phone,
        national_id="STUDENT-1",
        **kwargs,
    )


def lease(org, prop, person, label):
    unit = Unit.objects.create(organization=org, property=prop, name=label, rent_amount=1500)
    return Lease.objects.create(
        organization=org,
        tenant=person,
        unit=unit,
        reference=label,
        start_date=date(2026, 1, 1),
        end_date=date(2027, 12, 31),
        monthly_rent=1500,
    )


def test_optional_details_extend_the_same_tenant_without_accounts(inventory):
    client, org, _, _, _ = inventory
    users = get_user_model().objects.count()
    response = client.post(
        "/api/v1/tenants/",
        {
            "full_name": "Student Tenant",
            "phone_number": "0971234567",
            "sponsor_name": "Parent Contact",
            "sponsor_phone": "0973334444",
            "sponsor_relationship": "Parent",
            "institution": "College",
            "student_number": "ST-123",
        },
        format="json",
    )
    assert response.status_code == 201, response.data
    person = Tenant.objects.get(public_id=response.data["id"])
    extension = TenantAccommodationDetails.objects.get(tenant=person)
    assert extension.sponsor_phone == "+260973334444"
    assert extension.tenant_id == person.pk
    assert get_user_model().objects.count() == users
    assert OrganizationMembership.objects.filter(organization=org).count() == 1
    updated = client.patch(
        f"/api/v1/tenants/{person.public_id}/", {"sponsor_name": "Updated Parent"}, format="json"
    )
    assert updated.status_code == 200
    assert updated.data["sponsor_name"] == "Updated Parent"
    assert updated.data["institution"] == "College"
    assert TenantAccommodationDetails.objects.count() == 1
    assert (
        client.patch(
            f"/api/v1/tenants/{person.public_id}/", {"sponsor_phone": "invalid"}, format="json"
        ).status_code
        == 400
    )
    listed = client.get("/api/v1/tenants/").json()["response_data"][0]
    assert listed["sponsor_phone"].endswith("4444") and listed["sponsor_phone"].startswith("••••")


def test_student_requirements_have_document_specific_context(inventory):
    client, org, student, ordinary, _ = inventory
    assert (
        client.patch(
            f"/api/v1/properties/{student.public_id}/",
            {"rental_profile": {"preset": "student"}},
            format="json",
        ).status_code
        == 200
    )
    student.refresh_from_db()
    person = tenant(org)
    first = lease(org, student, person, "Bed A")
    lease(org, ordinary, person, "Flat A")
    assert missing_details(person) == []
    require_document_details(person, property=student)
    with pytest.raises(ValidationError):
        require_document_details(person, property=ordinary)
    assert document_billing_address(person, first.unit) == f"{student.address} · Bed A"
    assert person.billing_address == ""
    person.national_id = ""
    with pytest.raises(ValidationError):
        require_document_details(person, property=student)


def test_missing_filter_matches_effective_property_and_workspace_rules(inventory):
    client, org, student, ordinary, _ = inventory
    student.rental_profile = {"preset": "student"}
    student.save()
    ordinary.rental_profile = {"preset": "residential"}
    ordinary.save()
    student_tenant = tenant(org)
    lease(org, student, student_tenant, "Bed A")
    strict_tenant = tenant(org, "+260972345678")
    lease(org, ordinary, strict_tenant, "Flat A")
    unplaced = tenant(org, "+260973456789")

    def missing_ids():
        return {
            row["id"]
            for row in client.get("/api/v1/tenants/?details=missing").json()["response_data"]
        }

    assert missing_ids() == {str(strict_tenant.public_id), str(unplaced.public_id)}
    org.rental_profile = {"preset": "boarding"}
    org.save()
    assert missing_ids() == {str(strict_tenant.public_id)}


@pytest.mark.parametrize(
    "value",
    [
        [],
        {"preset": []},
        {"preset": "unknown"},
        {"billing_address_required": "false"},
        {"national_id_required": False},
    ],
)
def test_profile_registry_rejects_malformed_or_unsafe_settings(inventory, value):
    client, org, prop, _, _ = inventory
    for path in [
        f"/api/v1/organizations/{org.public_id}/",
        f"/api/v1/properties/{prop.public_id}/",
    ]:
        assert client.patch(path, {"rental_profile": value}, format="json").status_code == 400


def test_managers_cannot_relax_requirements(inventory):
    client, org, prop, _, membership = inventory
    membership.role = "manager"
    membership.save()
    PropertyAssignment.objects.create(organization=org, property=prop, membership=membership)
    response = client.patch(
        f"/api/v1/properties/{prop.public_id}/",
        {"rental_profile": {"preset": "student"}},
        format="json",
    )
    assert response.status_code == 403
    prop.refresh_from_db()
    assert prop.rental_profile == {}


def test_tenant_list_requirements_and_extension_have_flat_queries(inventory):
    client, org, _, _, _ = inventory
    tenant(org)
    with CaptureQueriesContext(connection) as small:
        assert client.get("/api/v1/tenants/").status_code == 200
    Tenant.objects.bulk_create(
        [
            Tenant(organization=org, full_name=f"Tenant {n}", phone_number=f"+26097000{n:04}")
            for n in range(49)
        ]
    )
    with CaptureQueriesContext(connection) as full:
        response = client.get("/api/v1/tenants/")
    assert len(response.json()["response_data"]) == 50
    assert len(small) == len(full), (len(small), len(full))
