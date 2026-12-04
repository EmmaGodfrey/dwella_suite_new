import pytest

from apps.billing.tests import make_lease, member_client
from apps.organizations.models import Organization
from apps.tenants.details import missing_details

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup():
    org = Organization.objects.create(name="Tenant details")
    client = member_client(org, "landlord", "details-manager")
    lease = make_lease(org, active=False)
    lease.tenant.tpin = "0123456789"
    lease.tenant.national_id = "123456/10/1"
    lease.tenant.billing_address = "Plot 1, Lusaka"
    lease.tenant.save()
    return org, client, lease


def test_individual_company_and_foreign_checklists():
    individual = {
        "full_name": "Jane Banda",
        "phone_number": "+260971234567",
        "tpin": "0123456789",
        "national_id": "P123456",
        "identity_type": "passport",
        "identity_country": "MW",
        "billing_address": "Plot 1",
    }
    assert missing_details(individual) == []
    company = {**individual, "tenant_type": "company", "national_id": ""}
    assert {item["field"] for item in missing_details(company)} == {
        "company_registration",
        "representative_name",
        "representative_phone",
    }
    company.update(
        company_registration="REG-1",
        representative_name="Jane",
        representative_phone="+260971234567",
    )
    assert missing_details(company) == []


def test_tpin_is_needed_by_companies_only():
    student = {
        "full_name": "Chanda Mwila",
        "phone_number": "+260971234567",
        "tpin": "",
        "national_id": "STU-2026-114",
        "identity_type": "student_id",
        "identity_country": "ZM",
        "billing_address": "Hostel 2, Room 4",
    }
    assert missing_details(student) == []
    for identity_type in ("nrc", "passport", "other", "student_id"):
        for country in ("ZM", "GB"):
            person = {**student, "identity_type": identity_type, "identity_country": country}
            assert missing_details(person) == []
    company = {
        **student,
        "tenant_type": "company",
        "company_registration": "REG-1",
        "representative_name": "Chanda",
        "representative_phone": "+260971234567",
    }
    assert [item["field"] for item in missing_details(company)] == ["tpin"]
    assert missing_details({**company, "tpin": "0123456789"}) == []
    # Identification is still needed for an individual.
    assert [item["field"] for item in missing_details({**student, "national_id": ""})] == [
        "national_id"
    ]


def test_missing_filter_ignores_individual_tpin_but_flags_companies(setup):
    org, client, lease = setup
    tenant = lease.tenant
    tenant.tpin = ""
    tenant.save()
    rows = client.get("/api/v1/tenants/?details=missing").json()["response_data"]
    rows = rows["results"] if isinstance(rows, dict) else rows
    assert tenant.full_name not in {row["full_name"] for row in rows}
    tenant.tenant_type = "company"
    tenant.company_registration = "REG-1"
    tenant.representative_name = "Jane"
    tenant.representative_phone = "+260971234567"
    tenant.save()
    rows = client.get("/api/v1/tenants/?details=missing").json()["response_data"]
    rows = rows["results"] if isinstance(rows, dict) else rows
    assert any(row["full_name"] == tenant.full_name for row in rows)


def test_list_masks_identifiers_detail_edits_and_missing_filter(setup):
    _, client, lease = setup
    listed = client.get("/api/v1/tenants/").json()["response_data"][0]
    assert listed["tpin"] == "••••6789"
    assert listed["national_id"] == "••••10/1"
    path = f"/api/v1/tenants/{lease.tenant.public_id}/"
    assert client.get(path).json()["response_data"]["tpin"] == "0123456789"
    assert client.patch(path, {"tpin": "wrong"}, format="json").status_code == 400
    assert client.patch(path, {"representative_phone": "123"}, format="json").status_code == 400
    assert client.patch(path, {"identity_country": "Zambia"}, format="json").status_code == 400
    response = client.patch(path, {"billing_address": ""}, format="json")
    assert response.status_code == 200
    assert response.json()["response_data"]["missing_details"] == [
        {"field": "billing_address", "label": "Billing address"}
    ]
    filtered = client.get("/api/v1/tenants/?details=missing").json()["response_data"]
    assert len(filtered) == 1


def test_tenant_details_remain_workspace_scoped(setup):
    _, _, lease = setup
    outside = Organization.objects.create(name="Outside details")
    client = member_client(outside, "landlord", "outside-details")
    assert client.get(f"/api/v1/tenants/{lease.tenant.public_id}/").status_code == 404
    tenant = member_client(lease.organization, "tenant", "details-tenant")
    assert tenant.get(f"/api/v1/tenants/{lease.tenant.public_id}/").status_code == 403
