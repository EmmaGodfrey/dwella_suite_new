from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.organizations.models import Organization

from .beds import add_beds
from .models import Property, RoomGroup, Unit


def test_bed_batch_queries_are_flat_at_one_and_fifty(db):
    org = Organization.objects.create(name="Bed batch query probe")
    prop = Property.objects.create(organization=org, name="Boarding", address="Plot 1")
    room = RoomGroup.objects.create(
        organization=org, property=prop, name="Room", arrangement="beds"
    )
    # Warm up the workspace policy so creation is measured equally for both sizes.
    from apps.subscriptions.models import WorkspaceAccessPolicy

    WorkspaceAccessPolicy.objects.create(organization=org)
    measurements = []
    for size in (1, 50):
        with CaptureQueriesContext(connection) as queries:
            result = add_beds(
                room,
                {
                    "names": [f"{size} - Bed {n}" for n in range(size)],
                    "rent_amount": Decimal("100"),
                    "confirm": True,
                },
            )
        assert result["count"] == size and len(result["ids"]) == size
        measurements.append(len(queries))
    assert measurements[1] <= measurements[0] + 1, measurements
    assert Unit.objects.filter(room_group=room).count() == 51
    print({"bed_batch_queries_1_50": measurements})
