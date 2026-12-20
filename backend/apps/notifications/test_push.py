import base64
import json
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone

from apps.accounts.models import DeviceSession
from apps.billing.services import record_payment
from apps.common.provider_http import ProviderRejected
from apps.maintenance.services import create_request
from apps.organizations.models import OrganizationMembership
from apps.portal.tests import account, home  # noqa: F401

from . import push
from .models import NotificationPreferences, NotificationRead, PushNotice

pytestmark = pytest.mark.django_db
PEM = (
    rsa.generate_private_key(public_exponent=65537, key_size=2048)
    .private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    .decode()
)
KEY = json.dumps({"project_id": "dwella", "client_email": "push@dwella", "private_key": PEM})


def at(hour):
    day = timezone.localdate()
    return datetime(day.year, day.month, day.day, hour, tzinfo=ZoneInfo("Africa/Lusaka"))


@pytest.fixture(autouse=True)
def google(settings):
    cache.clear()
    settings.PUSH_ENABLED = True
    settings.FIREBASE_SERVICE_ACCOUNT = KEY
    with (
        patch.object(push, "post_form", return_value={"access_token": "google"}),
        patch.object(push, "post_json", return_value={"name": "1"}) as post,
    ):
        yield post


def phone(user, name="a", checked=True):
    return DeviceSession.objects.create(
        user=user, key_hash=f"{user.pk}-{name}", platform="android",
        push_token=f"address-{user.pk}-{name}",
        push_checked_at=timezone.now() - timedelta(hours=1) if checked else None,
    )


def titles(post):
    return [call.args[1]["message"]["notification"]["title"] for call in post.call_args_list]


def pay(home):  # noqa: F811
    return record_payment(
        invoice=home["invoice"], amount=Decimal("50"), method="cash", paid_on=timezone.localdate()
    )


def test_a_phone_hears_only_about_what_happens_after_it_signs_in(home, google):  # noqa: F811
    phone(home["user"], checked=False)
    assert push.run_push(at(12)) == (1, 0)
    pay(home)
    assert push.run_push(at(12)) == (1, 1)
    assert titles(google) == ["A payment was recorded"]
    assert push.run_push(at(12)) == (1, 0)


def test_messages_carry_no_names_amounts_or_references(home, google):  # noqa: F811
    _, manager = account(home["org"], "landlord", "boss")
    boss = OrganizationMembership.objects.get(user__username="boss").user
    phone(boss)
    push.run_push(at(12))
    NotificationRead.objects.all().delete()
    sent = json.dumps([call.args[1] for call in google.call_args_list])
    assert google.called
    for private in (home["lease"].tenant.full_name, home["invoice"].reference, "900"):
        assert private not in sent


def test_people_only_hear_about_their_own_records(home, google):  # noqa: F811
    phone(home["user"])
    other, _ = account(home["org"], "tenant", "unlinked")
    phone(other)
    manager, _ = account(home["org"], "manager", "no-properties")
    phone(manager)
    push.run_push(at(12))
    reached = {call.args[1]["message"]["token"] for call in google.call_args_list}
    assert reached == {f"address-{home['user'].pk}-a"}


@pytest.mark.parametrize("change", ["inactive", "suspended", "removed"])
def test_lost_access_stops_notifications(home, google, change):  # noqa: F811
    phone(home["user"])
    if change == "inactive":
        home["user"].is_active = False
        home["user"].save()
    elif change == "suspended":
        home["org"].is_active = False
        home["org"].save()
    else:
        home["user"].organization_memberships.update(is_active=False)
    push.run_push(at(12))
    assert not google.called


def test_read_alerts_and_turned_off_kinds_are_not_sent(home, google):  # noqa: F811
    phone(home["user"])
    for alert in push.alerts_for(home["user"]):
        NotificationRead.objects.create(
            organization=home["org"], user=home["user"], key=alert["id"]
        )
    NotificationPreferences.objects.create(user=home["user"], in_app_payment=False)
    pay(home)
    push.run_push(at(12))
    assert not google.called


def test_overdue_rent_waits_for_the_morning_but_payments_do_not(home, google):  # noqa: F811
    phone(home["user"])
    push.run_push(at(23))
    assert titles(google) == ["A payment was recorded"]
    google.reset_mock()
    push.run_push(at(8))
    assert titles(google) == ["Rent is overdue"]


def test_many_new_alerts_become_one_message(home, google):  # noqa: F811
    phone(home["user"])
    for n in range(4):
        create_request(
            organization=home["org"], property=home["lease"].unit.property,
            unit=home["lease"].unit, tenant=home["lease"].tenant, title=f"Tap {n}",
            description="", category="plumbing", priority="normal", reported_by=home["user"],
        )
    push.run_push(at(12))
    assert len(google.call_args_list) == 1
    assert titles(google)[0].startswith("You have ")


@pytest.mark.parametrize("code, kept", [("http_404", False), ("http_400", False),
                                        ("http_403", True)])
def test_one_bad_phone_does_not_stop_the_others(home, google, code, kept):  # noqa: F811
    bad = phone(home["user"], "bad")
    phone(home["user"], "good")

    def reply(url, payload, headers):
        if payload["message"]["token"].endswith("bad"):
            raise ProviderRejected(code)
        return {}

    google.side_effect = reply
    _, sent = push.run_push(at(12))
    assert sent >= 1
    bad.refresh_from_db()
    assert bool(bad.push_token) is kept


@pytest.mark.parametrize("error", [ProviderRejected("http_503"), ProviderRejected("http_429"),
                                   TimeoutError()])
def test_an_outage_is_retried_and_loses_nothing(home, google, error):  # noqa: F811
    phone(home["user"])
    google.side_effect = error
    assert push.run_push(at(12)) == (0, 0)
    assert not PushNotice.objects.exists()
    google.side_effect = None
    assert push.run_push(at(12))[1] >= 1


@pytest.mark.parametrize("value", ["", "not json", "{}", base64.b64encode(b"[1]").decode()])
def test_off_without_a_usable_key(home, google, settings, value):  # noqa: F811
    phone(home["user"])
    settings.FIREBASE_SERVICE_ACCOUNT = value
    assert push.run_push() == (0, 0)
    call_command("run_push")
    assert not google.called


def test_base64_key_and_switch(settings):
    settings.FIREBASE_SERVICE_ACCOUNT = base64.b64encode(KEY.encode()).decode()
    assert push.push_ready()
    settings.PUSH_ENABLED = False
    assert not push.push_ready()


def test_failed_google_sign_in_does_not_reveal_the_key(home, google, caplog):  # noqa: F811
    phone(home["user"])
    with patch.object(push, "post_form", side_effect=ValueError(PEM)):
        assert push.run_push(at(12)) == (0, 0)
    assert "PRIVATE KEY" not in caplog.text and "ValueError" in caplog.text


def test_old_notices_are_forgotten_once_the_alert_is_gone(home, google):  # noqa: F811
    phone(home["user"])
    PushNotice.objects.create(user=home["user"], key="gone:1")
    PushNotice.objects.update(created_at=timezone.now() - timedelta(days=8))
    push.run_push(at(12))
    assert not PushNotice.objects.filter(key="gone:1").exists()
