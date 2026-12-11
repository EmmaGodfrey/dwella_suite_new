import pytest

from . import test_inventory
from .models import Property

inventory = test_inventory.inventory


@pytest.mark.parametrize("preset", ["student", "boarding"])
def test_land_cannot_be_created_with_accommodation_use(inventory, preset):
    client, org, _, _, _ = inventory
    response = client.post(
        "/api/v1/properties/",
        {
            "name": "Land",
            "address": "Plot 3",
            "property_type": "land",
            "rental_profile": {"preset": preset},
        },
        format="json",
    )
    assert response.status_code == 400, response.data
    assert "rental_profile" in response.json()["response_data"]
    assert not Property.objects.filter(organization=org, name="Land").exists()


@pytest.mark.parametrize("preset", ["student", "boarding"])
def test_house_allows_accommodation_but_cannot_change_to_land(inventory, preset):
    client, _, prop, _, _ = inventory
    url = f"/api/v1/properties/{prop.public_id}/"
    assert (
        client.patch(url, {"rental_profile": {"preset": preset}}, format="json").status_code == 200
    )
    assert client.patch(url, {"property_type": "land"}, format="json").status_code == 400
    prop.refresh_from_db()
    assert prop.property_type == "house"
    assert (
        client.patch(
            url,
            {
                "property_type": "land",
                "rental_profile": {"preset": "custom"},
            },
            format="json",
        ).status_code
        == 200
    )
    assert (
        client.patch(url, {"rental_profile": {"preset": preset}}, format="json").status_code == 400
    )
    prop.refresh_from_db()
    assert prop.rental_profile == {"preset": "custom"}


def test_inherited_student_default_cannot_make_land_accommodation(inventory):
    client, org, prop, _, _ = inventory
    org.rental_profile = {"preset": "student"}
    org.save()
    url = f"/api/v1/properties/{prop.public_id}/"
    assert client.patch(url, {"property_type": "land"}, format="json").status_code == 400
    assert (
        client.patch(
            url,
            {
                "property_type": "land",
                "rental_profile": {"preset": "custom"},
            },
            format="json",
        ).status_code
        == 200
    )
    assert client.patch(url, {"rental_profile": {}}, format="json").status_code == 400
    response = client.post(
        "/api/v1/properties/",
        {
            "name": "Inherited land",
            "address": "Plot 3",
            "property_type": "land",
        },
        format="json",
    )
    assert response.status_code == 400


@pytest.mark.parametrize("preset", ["student", "boarding"])
def test_workspace_change_requires_land_override_and_is_tenant_scoped(inventory, preset):
    client, org, prop, _, _ = inventory
    prop.property_type = "land"
    prop.save()
    url = f"/api/v1/organizations/{org.public_id}/"
    assert (
        client.patch(url, {"rental_profile": {"preset": preset}}, format="json").status_code == 400
    )
    org.refresh_from_db()
    assert org.rental_profile == {}
    prop.rental_profile = {"preset": "custom"}
    prop.save()
    from apps.organizations.models import Organization

    other_org = Organization.objects.create(name="Other workspace")
    Property.objects.create(
        organization=other_org, name="Other land", property_type="land", address="Other"
    )
    assert (
        client.patch(url, {"rental_profile": {"preset": preset}}, format="json").status_code == 200
    )
