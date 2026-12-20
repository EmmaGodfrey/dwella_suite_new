from django.conf import settings
from django.db import models

from apps.common.models import TimeStampedModel, UUIDModel


class ProviderCredential(models.Model):
    name = models.CharField(max_length=80, primary_key=True)
    encrypted_value = models.BinaryField(editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    def __str__(self):
        return self.name


class ProviderCredentialProof(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    last_counter = models.BigIntegerField(default=-1)

    def __str__(self):
        return f"Credential proof for user {self.user_id}"


class PlatformSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    handy_agent_enabled = models.BooleanField(default=False)
    runtime_config = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return "Platform settings"


class SupportSession(UUIDModel, TimeStampedModel):
    admin = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="support_sessions"
    )
    organization = models.ForeignKey(
        "organizations.Organization", on_delete=models.CASCADE, related_name="support_sessions"
    )
    reason = models.CharField(max_length=300)
    # The admin's sign-in that opened this session; it ends when that device signs out.
    device = models.ForeignKey(
        "accounts.DeviceSession", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    started_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["admin", "organization", "ended_at", "expires_at"])]

    def __str__(self):
        return f"{self.admin} in {self.organization}"


class AuditEvent(UUIDModel, TimeStampedModel):
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="audit_events",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        related_name="audit_events",
    )
    action = models.CharField(max_length=120, db_index=True)
    resource_type = models.CharField(max_length=120, blank=True)
    resource_id = models.CharField(max_length=120, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    request_id = models.CharField(max_length=120, blank=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.action
