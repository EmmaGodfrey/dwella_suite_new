import re

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.models import TermsAcceptance
from apps.accounts.terms import TERMS_VERSION
from apps.organizations.models import OrganizationMembership

pytestmark = pytest.mark.django_db
URL = "/api/v1/accounts/register/"
PAYLOAD = {
    "first_name": "Moses",
    "last_name": "Chileshe",
    "email": "moses@example.com",
    "password": "Lakeview9!Permanent",
    "terms_version": TERMS_VERSION,
}


@pytest.fixture(autouse=True)
def registration_settings(settings):
    settings.BETA_REGISTRATION_OPEN = True
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    cache.clear()
    yield
    cache.clear()


def test_signup_cannot_grant_platform_or_workspace_privileges():
    client = APIClient()
    response = client.post(
        URL,
        {
            **PAYLOAD,
            "is_staff": True,
            "is_superuser": True,
            "role": "landlord",
            "organization": "other",
        },
        format="json",
    )
    assert response.status_code == 200
    data = response.json()["response_data"]
    assert data["token"]
    user = get_user_model().objects.get(email=PAYLOAD["email"])
    assert user.check_password(PAYLOAD["password"])
    assert not user.is_staff and not user.is_superuser
    assert not OrganizationMembership.objects.filter(user=user).exists()
    assert data["user"]["access"]["persona"] == "unassigned"
    client.credentials(HTTP_AUTHORIZATION="Token " + data["token"])
    assert data["user"]["email_verification"]["required"]
    assert client.get("/api/v1/organizations/onboarding/").status_code == 403
    token = re.search(r"token=([A-Za-z0-9_-]+)", mail.outbox[-1].body)[1]
    assert (
        APIClient()
        .post("/api/v1/accounts/email-verification/confirm/", {"token": token})
        .status_code
        == 200
    )
    assert client.get("/api/v1/organizations/onboarding/").json()["response_data"]["needs_setup"]


def test_registration_switch_keeps_signups_closed(settings):
    settings.BETA_REGISTRATION_OPEN = False
    client = APIClient()
    assert client.get(URL).json()["response_data"] == {
        "open": False, "beta_open_date": settings.BETA_OPEN_DATE,
        "terms_version": TERMS_VERSION,
    }
    assert client.post(URL, PAYLOAD, format="json").status_code == 403
    assert not get_user_model().objects.exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("password", "1234567890"),
        ("password", "short"),
        ("email", "not-email"),
        ("email", "user@mailinator.com"),
        ("first_name", " "),
        ("last_name", "x" * 151),
    ],
)
def test_registration_validates_input(field, value):
    response = APIClient().post(URL, {**PAYLOAD, field: value}, format="json")
    assert response.status_code == 400
    assert not get_user_model().objects.exists()


def test_signup_records_the_accepted_terms():
    assert APIClient().post(URL, PAYLOAD, format="json").status_code == 200
    acceptance = TermsAcceptance.objects.get()
    assert acceptance.user.email == PAYLOAD["email"]
    assert acceptance.version == TERMS_VERSION
    assert acceptance.accepted_at


@pytest.mark.parametrize("value", [None, "", " ", "2020-01-01", False, True, [TERMS_VERSION]])
def test_signup_needs_the_current_terms(value):
    response = APIClient().post(URL, {**PAYLOAD, "terms_version": value}, format="json")
    assert response.status_code == 400
    assert "terms_version" in response.json()["response_data"]
    assert not get_user_model().objects.exists()


def test_signup_without_terms_is_refused():
    payload = {key: value for key, value in PAYLOAD.items() if key != "terms_version"}
    response = APIClient().post(URL, payload, format="json")
    assert response.status_code == 400
    assert response.json()["response_data"]["terms_version"] == [
        "Accept the Dwella terms to create an account."
    ]
    assert not get_user_model().objects.exists()
    assert not TermsAcceptance.objects.exists()


def test_existing_email_is_case_insensitive_and_does_not_issue_token():
    user = get_user_model().objects.create_user(
        username="existing", email="MOSES@example.com", password="OriginalPassphrase27!"
    )
    response = APIClient().post(URL, PAYLOAD, format="json")
    assert response.status_code == 400
    assert "token" not in response.json()["response_data"]
    user.refresh_from_db()
    assert user.check_password("OriginalPassphrase27!")
    assert get_user_model().objects.count() == 1
    assert not TermsAcceptance.objects.exists()


def test_registration_is_rate_limited():
    client = APIClient()
    for _ in range(5):
        assert client.post(URL, {}, format="json").status_code == 400
    assert client.post(URL, PAYLOAD, format="json").status_code == 429


def test_availability_checks_do_not_consume_registration_attempts():
    client = APIClient()
    for _ in range(8):
        assert client.get(URL).status_code == 200
    assert client.post(URL, PAYLOAD, format="json").status_code == 200
