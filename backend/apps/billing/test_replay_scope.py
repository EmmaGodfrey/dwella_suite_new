"""A repeated payment must not leak or crash when the person's properties changed."""
from uuid import uuid4

import pytest

from apps.organizations.models import PropertyAssignment
from apps.organizations.test_property_teams import team  # noqa: F401

from .models import Payment

URL = "/api/v1/billing/payments/record/"


@pytest.mark.django_db
def test_replay_after_losing_a_property_is_refused_whole(team):  # noqa: F811
    client = team["both"]
    body = {
        "tenant": str(team["shared_a"].tenant.public_id),
        "amount": "1500.00",
        "method": "cash",
        "operation_id": str(uuid4()),
    }
    first = client.post(URL, body, format="json")
    assert first.status_code == 201
    assert len(first.json()["response_data"]) == 2  # one receipt per property
    PropertyAssignment.objects.filter(
        membership=client.membership, property=team["beta"]
    ).delete()

    again = client.post(URL, body, format="json")

    assert again.status_code == 403
    assert "receipt_number" not in again.content.decode()
    assert Payment.objects.count() == 2
