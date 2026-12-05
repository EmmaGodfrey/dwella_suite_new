import pytest

from apps.billing.tests import member_client
from apps.organizations.models import Organization
from apps.properties.models import Property, Unit

pytestmark = pytest.mark.django_db


def test_archived_unit_not_reported_as_current_vacancy_loss():
    org = Organization.objects.create(name="Archive dashboard review")
    client = member_client(org, "landlord", "archive-dashboard-review-owner")
    prop = Property.objects.create(organization=org, name="Court", address="Road")
    unit = Unit.objects.create(
        organization=org, property=prop, name="Closed wing", rent_amount="1000"
    )
    assert client.post(f"/api/v1/properties/units/{unit.public_id}/archive/").status_code == 200
    response = client.get("/api/v1/properties/dashboard/")
    assert response.status_code == 200
    data = response.json()["response_data"]
    assert data["units"]["vacant"] == 0, data["units"]
    assert data["finance"]["vacancy_loss"] == 0, data["finance"]
