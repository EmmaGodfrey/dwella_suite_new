from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.audit.models import AuditEvent
from apps.billing.models import Invoice, Payment
from apps.billing.services import generate_rent_invoices, record_payment
from apps.billing.tests import THIS_MONTH, make_lease
from apps.marketing.models import BetaApplication
from apps.notifications.models import PhoneMessagingConsent, WhatsAppBinding, WhatsAppInbound
from apps.organizations.models import Organization, OrganizationMembership, TeamInvitation
from apps.tenants.models import Tenant

from .deletion import process_due
from .models import (
    AccountDeletion,
    DeviceSession,
    IdentityVerification,
    PasswordResetRequest,
    TenantInvitation,
    TwoFactorDevice,
    UserProfile,
)
from .sessions import hash_key

pytestmark = pytest.mark.django_db
User = get_user_model()
URL = "/api/v1/accounts/deletion/"
PASSWORD = "a-long-sample-pass-2026"
ZERO_BALANCE = dict.fromkeys(("available", "awaiting_settlement", "processing"), Decimal(0))


@pytest.fixture(autouse=True)
def quiet(settings, tmp_path):
    cache.clear()
    settings.MEDIA_ROOT = tmp_path
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    with patch("apps.accounts.deletion.send_account_mail", return_value=True) as mail:
        yield mail


def person(name, org=None, role=None):
    user = User.objects.create_user(
        username=name, email=f"{name}@example.com", password=PASSWORD,
        first_name="Natasha", last_name="Banda",
    )
    if org:
        OrganizationMembership.objects.create(organization=org, user=user, role=role)
    key = f"key-{name}"
    DeviceSession.objects.create(user=user, key_hash=hash_key(key), platform="android")
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Token {key}")
    return user, client


@pytest.fixture
def home():
    org = Organization.objects.create(name="Kafue Ridge")
    boss, boss_client = person("boss", org, "landlord")
    tenant_user, tenant_client = person("natasha", org, "tenant")
    lease = make_lease(org)
    lease.tenant.user = tenant_user
    lease.tenant.save()
    generate_rent_invoices(org, THIS_MONTH)
    invoice = Invoice.objects.get(tenant=lease.tenant)
    record_payment(
        invoice=invoice, amount=Decimal("100"), method="cash", paid_on=timezone.localdate(),
        recorded_by=boss,
    )
    return {
        "org": org, "lease": lease, "boss": boss, "boss_client": boss_client,
        "tenant_user": tenant_user, "tenant_client": tenant_client,
    }


def delete(client, **body):
    return client.post(URL, {"password": PASSWORD, **body}, format="json")


def finish(user):
    AccountDeletion.objects.filter(user=user).update(process_after=timezone.now())
    return process_due()


def test_account_without_transactions_goes_at_once(quiet, django_capture_on_commit_callbacks):
    user, client = person("new")
    pk = user.pk
    profile = UserProfile.objects.create(user=user, phone_number="+260971111111")
    profile.avatar.save("me.png", ContentFile(b"picture"))
    storage, name = profile.avatar.storage, profile.avatar.name
    assert client.get(URL).json()["response_data"]["immediate"] is True
    with django_capture_on_commit_callbacks(execute=True):
        response = delete(client)
    assert response.status_code == 200 and response.json()["response_data"]["deleted"] is True
    assert not User.objects.filter(pk=pk).exists()
    assert not storage.exists(name)
    assert AccountDeletion.objects.get().outcome == "deleted"
    assert client.get("/api/v1/accounts/me/").status_code in (401, 403)
    assert quiet.call_args.args[2] == "new@example.com"
    event = AuditEvent.objects.get(action="account.deleted")
    assert "new@example.com" not in str(event.metadata)


def test_account_with_transactions_waits_and_can_be_kept(home, quiet):
    user, client = home["tenant_user"], home["tenant_client"]
    response = delete(client)
    assert response.status_code == 202, response.content
    due = AccountDeletion.objects.get(user=user).process_after
    assert timedelta(days=29, hours=23) < due - timezone.now() <= timedelta(days=30)
    assert client.get("/api/v1/accounts/me/").status_code == 200
    assert client.get(URL).json()["response_data"]["scheduled_for"]
    assert process_due() == (0, 0)
    assert delete(client).status_code == 400  # Only one request at a time.
    assert client.delete(URL).status_code == 200
    AccountDeletion.objects.update(process_after=timezone.now())
    assert process_due() == (0, 0)
    user.refresh_from_db()
    assert user.is_active and user.email
    assert client.delete(URL).status_code == 400


def test_processing_removes_the_person_and_keeps_the_financial_records(home):
    user, client, org = home["tenant_user"], home["tenant_client"], home["org"]
    IdentityVerification.objects.create(user=user, legal_name="Natasha Banda")
    WhatsAppBinding.objects.create(user=user, phone="260971234567", auth_stamp="x")
    WhatsAppInbound.objects.create(
        number_id="1", provider_id="1", phone="260971234567", happened_at=timezone.now(),
        payload={"text": "private"},
    )
    PhoneMessagingConsent.objects.create(
        channel="sms", phone="260971234567", user=user, allowed=True, source="tenant_settings"
    )
    PasswordResetRequest.objects.create(email=user.email)
    BetaApplication.objects.create(name="N", phone="1", units="1", email=user.email)
    TenantInvitation.objects.create(
        organization=org, tenant=home["lease"].tenant, email=user.email, token_hash="h",
        expires_at=timezone.now(), accepted_at=timezone.now(), created_by=home["boss"],
        accepted_by=user,
    )
    TeamInvitation.objects.create(
        organization=org, email=user.email, role="manager", token_hash="t",
        expires_at=timezone.now() + timedelta(days=1),
    )
    paid = Payment.objects.count()
    delete(client)
    assert finish(user) == (1, 0)
    user.refresh_from_db()
    assert (user.email, user.get_full_name(), user.is_active) == ("", "Deleted user", False)
    assert "natasha" not in user.username and not user.has_usable_password()
    for model in (
        IdentityVerification, WhatsAppBinding, WhatsAppInbound, PhoneMessagingConsent,
        PasswordResetRequest, BetaApplication,
    ):
        assert not model.objects.exists(), model
    assert TenantInvitation.objects.get().email == ""
    assert TeamInvitation.objects.get().email == "" and TeamInvitation.objects.get().revoked_at
    assert not user.device_sessions.exists()
    assert not user.organization_memberships.filter(is_active=True).exists()
    # The tenancy belongs to the workspace as well, so it stays but opens no account.
    tenant = Tenant.objects.get(pk=home["lease"].tenant_id)
    assert tenant.user is None and tenant.full_name
    assert Payment.objects.count() == paid
    org.refresh_from_db()
    assert org.is_active
    assert AccountDeletion.objects.get().outcome == "anonymised"


def test_the_same_email_can_register_again(home):
    email = home["tenant_user"].email
    delete(home["tenant_client"])
    finish(home["tenant_user"])
    assert User.objects.create_user(username=email, email=email)


def test_only_property_admin_must_agree_to_close_the_workspace(home):
    refused = delete(home["boss_client"])
    assert refused.status_code == 400 and "Kafue Ridge" in refused.content.decode()
    assert not AccountDeletion.objects.exists()
    assert delete(home["boss_client"], close_workspace=True).status_code == 202
    assert finish(home["boss"]) == (1, 0)
    home["org"].refresh_from_db()
    assert home["org"].is_active is False
    assert Payment.objects.exists() and Invoice.objects.exists()


def test_workspace_continues_when_another_property_admin_remains(home):
    person("partner", home["org"], "landlord")
    assert home["boss_client"].get(URL).json()["response_data"]["closes_workspaces"] == []
    assert delete(home["boss_client"]).status_code == 202
    finish(home["boss"])
    home["org"].refresh_from_db()
    assert home["org"].is_active


def test_becoming_the_only_admin_while_waiting_holds_the_deletion(home, quiet):
    partner, _ = person("partner", home["org"], "landlord")
    delete(home["boss_client"])
    partner.is_active = False
    partner.save()
    quiet.reset_mock()
    assert finish(home["boss"]) == (0, 1)
    assert process_due() == (0, 1)
    assert quiet.call_count == 1  # Told once, not every night.
    home["org"].refresh_from_db()
    home["boss"].refresh_from_db()
    assert home["org"].is_active and home["boss"].email


def test_empty_workspace_is_erased_with_its_only_admin():
    org = Organization.objects.create(name="Never used")
    user, client = person("solo", org, "landlord")
    assert delete(client, close_workspace=True).json()["response_data"]["deleted"] is True
    assert not Organization.objects.filter(pk=org.pk).exists()
    assert not User.objects.filter(pk=user.pk).exists()


def test_workspace_with_other_people_is_never_erased_at_once():
    org = Organization.objects.create(name="Shared")
    _, client = person("solo", org, "landlord")
    person("helper", org, "manager")
    assert delete(client, close_workspace=True).status_code == 202
    assert Organization.objects.filter(pk=org.pk, is_active=True).exists()


@pytest.mark.parametrize(
    "money, words",
    [
        ({"available": Decimal("500")}, "Withdraw the rent balance"),
        ({"processing": Decimal("5")}, "still being processed"),
        ({"awaiting_settlement": Decimal("5")}, "still being processed"),
    ],
)
def test_money_must_settle_before_the_workspace_closes(home, money, words):
    with patch("apps.accounts.deletion.balance", return_value=ZERO_BALANCE | money):
        response = delete(home["boss_client"], close_workspace=True)
        assert response.status_code == 400 and words in response.content.decode()
    delete(home["boss_client"], close_workspace=True)
    with patch("apps.accounts.deletion.balance", return_value=ZERO_BALANCE | money):
        assert finish(home["boss"]) == (0, 1)
    assert process_due() == (1, 0)


def test_password_and_code_are_required():
    user, client = person("careful")
    assert client.post(URL, {}, format="json").status_code == 400
    assert client.post(URL, {"password": "wrong"}, format="json").status_code == 400
    TwoFactorDevice.objects.create(user=user, secret="JBSWY3DPEHPK3PXP", is_confirmed=True)
    assert delete(client).status_code == 400
    assert delete(client, code="000000").status_code == 400
    assert delete(client, code="abc").status_code == 400
    assert User.objects.filter(pk=user.pk).exists()
    with patch("apps.accounts.deletion.verify_totp", side_effect=lambda _, code: code == "123456"):
        assert delete(client, code="123456").status_code == 200


def test_attempts_are_limited():
    _, client = person("guess")
    codes = [client.post(URL, {"password": "wrong"}, format="json").status_code for _ in range(11)]
    assert codes[-1] == 429 and set(codes[:10]) == {400}


def test_signed_out_people_and_system_admins_are_refused(settings):
    settings.REQUIRE_ADMIN_MFA = False
    assert APIClient().get(URL).status_code in (401, 403)
    assert APIClient().post(URL, {}).status_code in (401, 403)
    user, client = person("root")
    user.is_staff = user.is_superuser = True
    user.save()
    assert delete(client).status_code == 403
    assert client.get(URL).json()["response_data"]["available"] is False


def test_suspended_workspace_members_can_still_delete(home):
    home["org"].is_active = False
    home["org"].save()
    assert delete(home["tenant_client"]).status_code == 202


def test_one_failure_does_not_stop_the_others(home):
    delete(home["tenant_client"])
    delete(home["boss_client"], close_workspace=True)
    AccountDeletion.objects.update(process_after=timezone.now())
    from . import deletion

    real = deletion._remove

    def flaky(row, user, closing):
        if user.pk == home["tenant_user"].pk:
            raise RuntimeError("storage")
        return real(row, user, closing)

    with patch.object(deletion, "_remove", flaky):
        assert process_due() == (1, 1)
    home["tenant_user"].refresh_from_db()
    assert home["tenant_user"].email  # Nothing half-removed.
    call_command("run_account_deletions")
    home["tenant_user"].refresh_from_db()
    assert home["tenant_user"].email == ""
