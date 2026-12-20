"""Phone notifications for the live alerts a person already sees in Dwella.

Nothing here decides who may see what: the same alert rules, property scope and
preferences as the website run again for every check. The message itself passes
through Google, so it carries no tenant names or amounts, only what to open.
"""

import base64
import binascii
import json
import logging
import time
from datetime import timedelta

import jwt
from django.conf import settings
from django.core.cache import cache
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import APIException

from apps.accounts.access_state import email_status
from apps.accounts.models import DeviceSession
from apps.accounts.sessions import IDLE_LIMIT
from apps.common.permissions import PORTFOLIO_ROLES, get_active_membership
from apps.common.property_scope import scope_for_membership
from apps.common.provider_http import ProviderRejected, post_form, post_json
from apps.organizations.models import OrganizationMembership
from apps.portal.access import portal_for

from .models import MessagingSettings, NotificationPreferences, NotificationRead, PushNotice
from .tenant_alerts import tenant_alerts
from .views import live_alerts, wanted

logger = logging.getLogger(__name__)
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
BATCH = 200
# Past this many at once, one message says how many there are.
SEPARATELY = 3
BODY = "Open Dwella to see the details."
# These answer something a person just did, so they are sent at any hour.
ANY_HOUR = {"payment", "payout", "withdrawal", "repair", "repair_update"}
TITLES = {
    "invoice": ("Rent is overdue", "A new invoice is ready"),
    "lease": "A lease needs your attention",
    "renewal": "A lease renewal needs your attention",
    "document": "A lease document was updated",
    "repair": "A repair was updated",
    "repair_update": "There is a new message about a repair",
    "payment": "A payment was recorded",
    "payout": "A payout needs your attention",
    "withdrawal": "Your withdrawal was updated",
    "cover": "A teammate is covering some properties",
}


class PushUnavailable(Exception):
    """Sending cannot continue for anyone, so the run stops and tries again later."""


def service_account():
    """The Firebase key: JSON, or the same JSON in base64."""
    raw = settings.FIREBASE_SERVICE_ACCOUNT.strip()
    try:
        if raw and not raw.startswith("{"):
            raw = base64.b64decode(raw, validate=True).decode()
        account = json.loads(raw)
        if all(account.get(key) for key in ("project_id", "client_email", "private_key")):
            return account
    except (binascii.Error, ValueError, AttributeError):
        pass
    return None


def push_ready():
    return bool(settings.PUSH_ENABLED and service_account())


def access_token(account):
    key = f"push:google-token:{account['client_email']}"
    if token := cache.get(key):
        return token
    now = int(time.time())
    try:
        assertion = jwt.encode(
            {
                "iss": account["client_email"],
                "scope": SCOPE,
                "aud": TOKEN_URL,
                "iat": now,
                "exp": now + 3600,
            },
            account["private_key"],
            algorithm="RS256",
        )
        token = post_form(
            TOKEN_URL,
            {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
            {},
        )["access_token"]
    except Exception as error:
        # The error can quote the key, so only its type is reported.
        raise PushUnavailable(type(error).__name__) from None
    cache.set(key, token, 3000)
    return token


def send(account, device, message):
    """True when delivered to Google, False when this phone can no longer be reached."""
    payload = {
        "message": {
            "token": device.push_token,
            "notification": {"title": message["title"], "body": message["body"]},
            "data": {"path": message["path"], "id": message["id"]},
            "android": {"priority": "HIGH", "notification": {"channel_id": "dwella_alerts"}},
            "apns": {"payload": {"aps": {"sound": "default"}}},
        }
    }
    url = f"https://fcm.googleapis.com/v1/projects/{account['project_id']}/messages:send"
    try:
        post_json(url, payload, {"Authorization": f"Bearer {access_token(account)}"})
    except ProviderRejected as error:
        if error.code == "http_403":
            return False  # An address from some other app; it must not hold up everyone else.
        if error.code in ("http_404", "http_400"):
            # The app was removed or its address changed; it registers again when opened.
            DeviceSession.objects.filter(pk=device.pk, push_token=device.push_token).update(
                push_token=""
            )
            return False
        raise PushUnavailable(error.code) from None
    except (OSError, ValueError) as error:
        raise PushUnavailable(type(error).__name__) from None
    return True


def alerts_for(user):
    """What this person sees on their notifications page right now."""
    membership = get_active_membership(user)
    if (
        not user.is_active
        or user.is_staff
        or user.is_superuser
        or membership is None
        or not membership.organization.is_active
        or email_status(user)["required"]
    ):
        return []
    organization = membership.organization
    if membership.role == OrganizationMembership.Role.TENANT:
        try:
            alerts = tenant_alerts(portal_for(user, organization), user)
        except APIException:
            return []  # Not linked to a tenancy, or the plan has no tenant app.
    elif membership.role in PORTFOLIO_ROLES:
        alerts = live_alerts(organization, scope_for_membership(membership), user)
    else:
        return []
    alerts = wanted(alerts, NotificationPreferences.objects.filter(user=user).first())
    read = set(
        NotificationRead.objects.filter(organization=organization, user=user).values_list(
            "key", flat=True
        )
    )
    return [alert | {"read": alert["id"] in read} for alert in alerts]


def is_quiet(now):
    hours = MessagingSettings.objects.first() or MessagingSettings()
    start, end = (
        value if hasattr(value, "hour") else timezone.datetime.strptime(value, "%H:%M").time()
        for value in (hours.quiet_from, hours.quiet_until)
    )
    current = timezone.localtime(now).time()
    return start <= current < end if start <= end else current >= start or current < end


def describe(alert):
    prefix = alert["id"].split(":")[0]
    title = TITLES.get(prefix, "You have a new notification")
    if isinstance(title, tuple):
        title = title[0] if alert["kind"] == "arrears" else title[1]
    return {"id": alert["id"], "title": title, "body": BODY, "path": alert["path"]}


def remember(user, keys):
    PushNotice.objects.bulk_create(
        [PushNotice(user=user, key=key) for key in keys], ignore_conflicts=True
    )


def notify(account, user, devices, now):
    """Send what is new for one person. Returns how many messages Google accepted."""
    alerts = alerts_for(user)
    current = {alert["id"] for alert in alerts}
    seen = set(PushNotice.objects.filter(user=user).values_list("key", flat=True))
    fresh = [alert for alert in alerts if alert["id"] not in seen]
    # A phone that just signed in shows the list itself; only later news is announced.
    established = [device for device in devices if device.push_checked_at]
    if not established:
        remember(user, [alert["id"] for alert in fresh])
        return 0
    remember(user, [alert["id"] for alert in fresh if alert["read"]])
    fresh = [alert for alert in fresh if not alert["read"]]
    if is_quiet(now):
        fresh = [alert for alert in fresh if alert["id"].split(":")[0] in ANY_HOUR]
    sent = 0
    if fresh:
        messages = [describe(alert) for alert in fresh]
        if len(messages) > SEPARATELY:
            messages = [
                {
                    "id": "summary",
                    "title": f"You have {len(messages)} new notifications",
                    "body": BODY,
                    "path": "/notifications",
                }
            ]
        for device in established:
            for message in messages:
                if not send(account, device, message):
                    break
                sent += 1
        remember(user, [alert["id"] for alert in fresh])
    # An alert that has gone can be forgotten, so the table stays small.
    PushNotice.objects.filter(user=user, created_at__lt=now - timedelta(days=7)).exclude(
        key__in=current
    ).delete()
    return sent


def run_push(now=None):
    """Check the people who have waited longest. Returns (people checked, messages sent)."""
    if not push_ready():
        return 0, 0
    now = now or timezone.now()
    account = service_account()
    reachable = DeviceSession.objects.exclude(push_token="").filter(
        last_used_at__gt=now - IDLE_LIMIT, user__is_active=True
    )
    waiting = list(
        reachable.order_by(F("push_checked_at").asc(nulls_first=True), "pk").values_list(
            "user_id", flat=True
        )[:BATCH]
    )
    checked = sent = 0
    for user_id in dict.fromkeys(waiting):
        devices = list(reachable.filter(user_id=user_id).select_related("user"))
        if not devices:
            continue
        try:
            sent += notify(account, devices[0].user, devices, now)
        except PushUnavailable as error:
            logger.warning("Phone notifications stopped: %s", error)
            break
        except Exception:
            logger.exception("Phone notifications failed for user %s", user_id)
        DeviceSession.objects.filter(pk__in=[device.pk for device in devices]).update(
            push_checked_at=now
        )
        checked += 1
    return checked, sent
