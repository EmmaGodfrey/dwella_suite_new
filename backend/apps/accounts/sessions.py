"""One sign-in per device.

Each sign-in has its own key, so signing out of the app leaves the website signed
in. Only a hash of the key is stored. Sign-ins made before this change use the
older shared token, which keeps working until that person signs out.
"""

import hashlib
import re
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.authtoken.models import Token
from rest_framework.generics import get_object_or_404
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.audit.services import record_event

from .email_verification import NoStoreAccountView
from .models import DeviceSession

MAX_SESSIONS = 20
IDLE_LIMIT = timedelta(days=90)
# Last use is shown to the person; hourly is precise enough and avoids a write per request.
SEEN_EVERY = timedelta(hours=1)
BROWSERS = (("Edg", "Edge"), ("OPR", "Opera"), ("Firefox", "Firefox"), ("Chrome", "Chrome"),
            ("Safari", "Safari"))
SYSTEMS = (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
           ("Mac OS", "Mac"), ("Linux", "Linux"))


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


def _described(request):
    """The device name shown in the signed-in list. Never used to authorise anything."""
    details = request.data.get("device") if hasattr(request.data, "get") else None
    details = details if isinstance(details, dict) else {}
    platform = details.get("platform")
    agent = request.META.get("HTTP_USER_AGENT", "")
    if platform in (DeviceSession.Platform.ANDROID, DeviceSession.Platform.IOS):
        name = details.get("name")
        name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()[:80] if isinstance(name, str) else ""
        return platform, name or "Dwella app"
    browser = next((label for key, label in BROWSERS if key in agent), "")
    system = next((label for key, label in SYSTEMS if key in agent), "")
    name = f"{browser} on {system}" if browser and system else browser or system or "Web browser"
    return DeviceSession.Platform.WEB, name


def start_session(user, request):
    """Create this device's sign-in and return its key, which is never stored."""
    key = secrets.token_hex(32)
    platform, name = _described(request)
    DeviceSession.objects.create(user=user, key_hash=hash_key(key), platform=platform, name=name)
    keep = DeviceSession.objects.filter(user=user).order_by("-last_used_at", "-pk")
    stale = list(keep.values_list("pk", flat=True)[MAX_SESSIONS:])
    DeviceSession.objects.filter(pk__in=stale).delete()
    return key


def find_session(key):
    session = (
        DeviceSession.objects.select_related("user").filter(key_hash=hash_key(key)).first()
    )
    if session is None:
        return None
    now = timezone.now()
    if session.last_used_at <= now - IDLE_LIMIT:
        session.delete()
        return None
    if session.last_used_at <= now - SEEN_EVERY:
        DeviceSession.objects.filter(pk=session.pk).update(last_used_at=now)
    return session


def current_session(request):
    auth = getattr(request, "auth", None)
    return auth if isinstance(auth, DeviceSession) else None


def end_current(request):
    auth = getattr(request, "auth", None)
    if isinstance(auth, DeviceSession | Token):
        type(auth).objects.filter(pk=auth.pk).delete()


def revoke_all(user, *, keep=None):
    """Sign the person out everywhere, optionally keeping one device."""
    Token.objects.filter(user=user).delete()
    sessions = DeviceSession.objects.filter(user=user)
    if keep is not None:
        sessions = sessions.exclude(pk=keep.pk)
    sessions.delete()


class DeviceSessionSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="public_id")
    current = serializers.SerializerMethodField()

    class Meta:
        model = DeviceSession
        fields = ["id", "platform", "name", "created_at", "last_used_at", "current"]

    def get_current(self, obj):
        current = current_session(self.context["request"])
        return bool(current and current.pk == obj.pk)


class SessionsView(NoStoreAccountView):
    """The person's own signed-in devices."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        sessions = DeviceSession.objects.filter(
            user=request.user, last_used_at__gt=timezone.now() - IDLE_LIMIT
        ).order_by("-last_used_at", "-pk")
        rows = DeviceSessionSerializer(sessions, many=True, context={"request": request}).data
        # A sign-in from before per-device sessions cannot be named, only signed out.
        older = Token.objects.filter(user=request.user).exists()
        return Response({"items": rows, "older_sign_in": older})

    @transaction.atomic
    def delete(self, request):
        """Sign out every other device."""
        current = current_session(request)
        revoke_all(request.user, keep=current)
        record_event(request, "account.other_devices_signed_out", request.user)
        return Response({"signed_out": True, "current_kept": current is not None})


class SessionView(NoStoreAccountView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def delete(self, request, public_id):
        session = get_object_or_404(DeviceSession, user=request.user, public_id=public_id)
        session.delete()
        record_event(request, "account.device_signed_out", request.user)
        return Response({"signed_out": True})


class PushTokenSerializer(serializers.Serializer):
    token = serializers.RegexField(r"^[A-Za-z0-9_:\-]+$", min_length=20, max_length=400)


class PushTokenView(NoStoreAccountView):
    """Register or clear phone notifications for the device making the request."""

    permission_classes = [IsAuthenticated]
    throttle_scope = "push_token"

    def session(self, request):
        session = current_session(request)
        if session is None or session.platform == DeviceSession.Platform.WEB:
            raise serializers.ValidationError("Sign in on the Dwella app to use notifications.")
        return session

    @transaction.atomic
    def put(self, request):
        session = self.session(request)
        data = PushTokenSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        token = data.validated_data["token"]
        # A phone has one address. Whoever signed in last on it receives its notices.
        DeviceSession.objects.filter(push_token=token).exclude(pk=session.pk).update(push_token="")
        DeviceSession.objects.filter(pk=session.pk).update(
            push_token=token, push_checked_at=None
        )
        return Response({"registered": True})

    def delete(self, request):
        DeviceSession.objects.filter(pk=self.session(request).pk).update(push_token="")
        return Response({"registered": False})
