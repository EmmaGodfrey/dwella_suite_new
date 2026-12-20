from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.audit.models import AuditEvent, SupportSession
from apps.organizations.models import Organization

from .models import DeviceSession
from .sessions import IDLE_LIMIT, MAX_SESSIONS, hash_key

pytestmark = pytest.mark.django_db
PASSWORD = "a-long-sample-pass-2026"
PUSH = "fcm-token:" + "x" * 60


@pytest.fixture(autouse=True)
def fresh_limits(settings):
    cache.clear()
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@pytest.fixture
def user():
    return get_user_model().objects.create_user(
        username="p@example.com", email="p@example.com", password=PASSWORD
    )


def sign_in(user, device=None, agent=""):
    client = APIClient()
    body = {"email": user.email, "password": PASSWORD}
    if device is not None:
        body["device"] = device
    response = client.post("/api/v1/accounts/login/", body, format="json", HTTP_USER_AGENT=agent)
    assert response.status_code == 200, response.content
    client.credentials(HTTP_AUTHORIZATION=f"Token {response.json()['response_data']['token']}")
    return client


def phone(user, name="Galaxy A15"):
    return sign_in(user, {"platform": "android", "name": name})


def signed_in(client):
    return client.get("/api/v1/accounts/me/").status_code == 200


def test_signing_out_of_the_app_leaves_the_website_signed_in(user):
    website, app = sign_in(user), phone(user)
    assert app.post("/api/v1/accounts/logout/").status_code == 200
    assert not signed_in(app)
    assert signed_in(website)


def test_only_a_hash_of_the_key_is_stored(user):
    client = sign_in(user)
    key = client._credentials["HTTP_AUTHORIZATION"].split()[1]
    session = DeviceSession.objects.get(user=user)
    assert session.key_hash == hash_key(key) and key not in session.key_hash
    stolen = APIClient()
    stolen.credentials(HTTP_AUTHORIZATION=f"Token {session.key_hash}")
    assert not signed_in(stolen)


def test_sign_ins_from_before_this_change_keep_working_and_can_sign_out(user):
    older = APIClient()
    older.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.create(user=user).key}")
    app = phone(user)
    assert signed_in(older)
    assert app.get("/api/v1/accounts/sessions/").json()["response_data"]["older_sign_in"] is True
    assert older.post("/api/v1/accounts/logout/").status_code == 200
    assert not signed_in(older) and signed_in(app)


def test_device_list_names_devices_and_never_returns_secrets(user):
    sign_in(user, agent="Mozilla/5.0 (Windows NT 10.0) Chrome/130 Safari/537 Edg/130")
    app = phone(user, "Galaxy\n A15")
    app.put("/api/v1/accounts/sessions/push/", {"token": PUSH}, format="json")
    response = app.get("/api/v1/accounts/sessions/")
    items = {item["name"]: item for item in response.json()["response_data"]["items"]}
    assert set(items) == {"Edge on Windows", "Galaxy A15"}
    assert items["Galaxy A15"]["current"] and not items["Edge on Windows"]["current"]
    assert "hash" not in response.content.decode() and PUSH not in response.content.decode()
    assert response["Cache-Control"]


@pytest.mark.parametrize("device", ["phone", {"platform": "toaster"}, {"platform": ["ios"]}, 5])
def test_unexpected_device_details_still_sign_in_as_a_website(user, device):
    sign_in(user, device)
    assert DeviceSession.objects.get(user=user).platform == "web"


def test_person_can_sign_out_one_device_but_not_someone_elses(user):
    website, app = sign_in(user), phone(user)
    other = get_user_model().objects.create_user(
        username="o@example.com", email="o@example.com", password=PASSWORD
    )
    theirs = sign_in(other)
    target = DeviceSession.objects.get(user=other)
    assert app.delete(f"/api/v1/accounts/sessions/{target.public_id}/").status_code == 404
    assert signed_in(theirs)
    web = DeviceSession.objects.get(user=user, platform="web")
    assert app.delete(f"/api/v1/accounts/sessions/{web.public_id}/").status_code == 200
    assert signed_in(app) and not signed_in(website)
    assert AuditEvent.objects.filter(action="account.device_signed_out", actor=user).exists()


def test_sign_out_other_devices_keeps_this_one_and_clears_older_sign_ins(user):
    website, app = sign_in(user), phone(user)
    Token.objects.create(user=user)
    assert app.delete("/api/v1/accounts/sessions/").status_code == 200
    assert signed_in(app) and not signed_in(website)
    assert not Token.objects.filter(user=user).exists()


def test_sessions_need_a_sign_in(user):
    assert APIClient().get("/api/v1/accounts/sessions/").status_code in (401, 403)
    assert APIClient().delete("/api/v1/accounts/sessions/").status_code in (401, 403)
    assert APIClient().put("/api/v1/accounts/sessions/push/", {}).status_code in (401, 403)


def test_deactivated_people_and_unused_sign_ins_are_refused(user):
    app = phone(user)
    DeviceSession.objects.update(last_used_at=timezone.now() - IDLE_LIMIT)
    assert not signed_in(app)
    assert not DeviceSession.objects.exists()
    app = phone(user)
    user.is_active = False
    user.save()
    assert not signed_in(app)


def test_last_use_is_refreshed_at_most_hourly(user):
    app = phone(user)
    recent = timezone.now() - timedelta(minutes=10)
    DeviceSession.objects.update(last_used_at=recent)
    signed_in(app)
    assert DeviceSession.objects.get().last_used_at == recent
    DeviceSession.objects.update(last_used_at=timezone.now() - timedelta(hours=2))
    signed_in(app)
    assert DeviceSession.objects.get().last_used_at > recent


def test_oldest_sign_ins_are_dropped_past_the_limit(user, settings):
    now = timezone.now()
    for n in range(MAX_SESSIONS):
        DeviceSession.objects.create(
            user=user, key_hash=f"{n:064d}", last_used_at=now - timedelta(days=n + 1)
        )
    app = phone(user)
    assert DeviceSession.objects.filter(user=user).count() == MAX_SESSIONS
    assert signed_in(app)
    assert not DeviceSession.objects.filter(key_hash=f"{MAX_SESSIONS - 1:064d}").exists()


def test_push_address_belongs_to_one_signed_in_phone(user):
    first = phone(user)
    assert first.put(
        "/api/v1/accounts/sessions/push/", {"token": PUSH}, format="json"
    ).status_code == 200
    other = get_user_model().objects.create_user(
        username="o@example.com", email="o@example.com", password=PASSWORD
    )
    second = phone(other)
    second.put("/api/v1/accounts/sessions/push/", {"token": PUSH}, format="json")
    assert DeviceSession.objects.get(push_token=PUSH).user == other
    second.post("/api/v1/accounts/logout/")
    assert not DeviceSession.objects.filter(push_token=PUSH).exists()


@pytest.mark.parametrize("token", ["", "short", "bad token with spaces " * 3, "x" * 401, None])
def test_malformed_push_address_is_refused(user, token):
    response = phone(user).put("/api/v1/accounts/sessions/push/", {"token": token}, format="json")
    assert response.status_code == 400


def test_website_cannot_register_for_phone_notifications(user):
    response = sign_in(user).put("/api/v1/accounts/sessions/push/", {"token": PUSH}, format="json")
    assert response.status_code == 400


def test_push_can_be_turned_off_without_signing_out(user):
    app = phone(user)
    app.put("/api/v1/accounts/sessions/push/", {"token": PUSH}, format="json")
    assert app.delete("/api/v1/accounts/sessions/push/").status_code == 200
    assert DeviceSession.objects.get().push_token == "" and signed_in(app)


def test_signing_out_ends_only_support_access_opened_on_that_device(user, settings):
    settings.REQUIRE_ADMIN_MFA = False
    user.is_staff = user.is_superuser = True
    user.save()
    org = Organization.objects.create(name="Workspace")
    website, app = sign_in(user), phone(user)
    started = website.post(
        "/api/v1/platform/support-sessions/",
        {"organization": str(org.public_id), "reason": "Helping with setup"},
        format="json",
    )
    assert started.status_code == 201, started.content
    session = SupportSession.objects.get()
    assert session.device.platform == "web"
    app.post("/api/v1/accounts/logout/")
    session.refresh_from_db()
    assert session.ended_at is None
    website.post("/api/v1/accounts/logout/")
    session.refresh_from_db()
    assert session.ended_at is not None
