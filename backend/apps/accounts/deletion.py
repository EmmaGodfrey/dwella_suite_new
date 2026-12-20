"""Deleting one's own account.

An account with no transactions goes straight away. One that has payments,
invoices, leases or signed documents waits ACCOUNT_DELETION_DAYS, and can be
kept during that time. Those records belong to the workspace too, so they stay;
the person's login, contact details, photo, ID document and devices do not.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import ProtectedError, Q, RestrictedError
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.audit.models import AuditEvent
from apps.audit.user_services import lock_target
from apps.billing.models import DepositDeduction, DepositEntry, Invoice, Payment, PaymentProof
from apps.documents.models import DocumentSignature, DocumentVersion, SignedLeaseOriginal
from apps.leases.models import Lease
from apps.marketing.models import BetaApplication
from apps.notifications.models import (
    NotificationPhoneLink,
    NotificationPreferences,
    NotificationRead,
    OperationalDelivery,
    PhoneMessagingConsent,
    PushNotice,
    WhatsAppBinding,
    WhatsAppInbound,
)
from apps.organizations.models import OrganizationMembership, TeamInvitation
from apps.payments.models import Collection, Destination, Withdrawal
from apps.payments.withdrawals import balance, largest_withdrawal
from apps.tenants.models import Tenant

from .account_mail import send_account_mail
from .email_verification import NoStoreAccountView
from .models import (
    AccountAccessState,
    AccountDeletion,
    EmailVerificationLink,
    GuidedTourState,
    HandyActionExecution,
    IdentityVerification,
    PasswordResetRequest,
    TenantInvitation,
    TwoFactorDevice,
    UatResult,
    UserProfile,
)
from .security import verify_totp
from .sessions import revoke_all

logger = logging.getLogger(__name__)
User = get_user_model()
LANDLORD = OrganizationMembership.Role.LANDLORD
UNRESOLVED = (Collection.Status.PENDING, Collection.Status.REVIEW)


def open_request(user):
    return AccountDeletion.objects.filter(
        user=user, completed_at__isnull=True, cancelled_at__isnull=True
    ).first()


def closing_workspaces(user):
    """Workspaces that would be left without a property admin."""
    closing = []
    for membership in user.organization_memberships.filter(
        is_active=True, role=LANDLORD
    ).select_related("organization"):
        if not OrganizationMembership.objects.filter(
            organization=membership.organization,
            role=LANDLORD,
            is_active=True,
            user__is_active=True,
        ).exclude(user=user).exists():
            closing.append(membership.organization)
    return closing


def blockers(user, closing):
    """Money that must finish moving before the account can go."""
    found = []
    if Collection.objects.filter(initiated_by=user, status__in=UNRESOLVED).exists():
        found.append("A payment you started is still being confirmed. Try again once it finishes.")
    for organization in closing:
        money = balance(organization)
        if (
            money["processing"] > 0
            or money["awaiting_settlement"] > 0
            or Collection.objects.filter(
                organization=organization, status__in=UNRESOLVED
            ).exists()
        ):
            found.append(f"Payments for {organization} are still being processed.")
        if any(
            largest_withdrawal(kind, money["available"]) for kind in settings.LENCO_WITHDRAWAL_FEES
        ):
            found.append(f"Withdraw the rent balance for {organization} first.")
    return found


def has_transactions(user, closing):
    tenant = Q(tenant__user=user)
    queries = [
        Invoice.objects.filter(tenant),
        Payment.objects.filter(tenant | Q(recorded_by=user) | Q(reversed_by=user)),
        Lease.objects.filter(tenant),
        PaymentProof.objects.filter(Q(submitted_by=user) | Q(reviewed_by=user)),
        DepositEntry.objects.filter(recorded_by=user),
        DepositDeduction.objects.filter(Q(proposed_by=user) | Q(decided_by=user)),
        Collection.objects.filter(initiated_by=user),
        Withdrawal.objects.filter(requested_by=user),
        Destination.objects.filter(approved_by=user),
        DocumentVersion.objects.filter(Q(created_by=user) | Q(landlord_signer=user)),
        DocumentSignature.objects.filter(user=user),
        SignedLeaseOriginal.objects.filter(uploaded_by=user),
    ]
    for organization in closing:
        here = {"organization": organization}
        queries += [
            Invoice.objects.filter(**here),
            Payment.objects.filter(**here),
            Lease.objects.filter(**here),
            Collection.objects.filter(**here),
            Withdrawal.objects.filter(**here),
            Destination.objects.filter(**here),
            # Other people rely on the workspace, so they get the waiting time too.
            OrganizationMembership.objects.filter(**here, is_active=True).exclude(user=user),
        ]
    return any(query.exists() for query in queries)


def require_own_deletion(user):
    if user.is_staff or user.is_superuser:
        raise PermissionDenied("Another system admin must remove a system admin account.")


def summary(user):
    if user.is_staff or user.is_superuser:
        return {
            "available": False,
            "message": "Another system admin must remove a system admin account.",
        }
    closing = closing_workspaces(user)
    pending = open_request(user)
    return {
        "available": True,
        "scheduled_for": pending.process_after if pending else None,
        "problem": pending.problem if pending else "",
        "immediate": not has_transactions(user, closing),
        "waiting_days": settings.ACCOUNT_DELETION_DAYS,
        "closes_workspaces": [str(organization) for organization in closing],
        "blockers": blockers(user, closing),
        "needs_code": TwoFactorDevice.objects.filter(user=user, is_confirmed=True).exists(),
    }


def _drop_file(field):
    """Delete a stored file once the change is certain."""
    if field:
        storage, name = field.storage, field.name

        def remove():
            try:
                storage.delete(name)
            except Exception:
                logger.exception("A deleted account's file could not be removed")

        transaction.on_commit(remove)


def _close_workspace(organization, user, *, erase):
    if erase:
        # Nothing was billed, signed or shared here, so there is nothing to keep.
        covers = [item.cover_image for item in organization.propertys.exclude(cover_image="")]
        try:
            with transaction.atomic():
                organization.delete()
        except (ProtectedError, RestrictedError):
            organization.refresh_from_db()
        else:
            for field in [organization.logo, *covers]:
                _drop_file(field)
            return
    email = user.email.strip().lower()
    organization.is_active = False
    if email and organization.email.strip().lower() == email:
        organization.email = ""
    profile = UserProfile.objects.filter(user=user).first()
    if profile and profile.phone_number and organization.phone_number == profile.phone_number:
        organization.phone_number = ""
    organization.save(update_fields=["is_active", "email", "phone_number", "updated_at"])
    Destination.objects.filter(organization=organization, enabled=True).update(enabled=False)


def _erase_personal_data(user):
    """Remove what Dwella holds about the person rather than about a tenancy."""
    email = user.email
    for model, field in ((UserProfile, "avatar"), (IdentityVerification, "document_image")):
        record = model.objects.filter(user=user).first()
        if record:
            _drop_file(getattr(record, field))

    phones = {
        *WhatsAppBinding.objects.filter(user=user).values_list("phone", flat=True),
        *NotificationPhoneLink.objects.filter(user=user).values_list("phone", flat=True),
    }
    # Replies and their content go with the messages they answer.
    WhatsAppInbound.objects.filter(phone__in=phones).delete()
    PhoneMessagingConsent.objects.filter(user=user).delete()
    for model in (
        AccountAccessState,
        EmailVerificationLink,
        GuidedTourState,
        IdentityVerification,
        NotificationPhoneLink,
        NotificationPreferences,
        NotificationRead,
        PushNotice,
        TwoFactorDevice,
        UatResult,
        UserProfile,
        WhatsAppBinding,
    ):
        model.objects.filter(user=user).delete()
    HandyActionExecution.objects.filter(actor=user).delete()

    held = OperationalDelivery.objects.filter(recipient_user=user)
    held.filter(status__in=("queued", "held")).update(status="cancelled", reason="account_deleted")
    held.update(recipient="", recipient_user=None)
    if email:
        PasswordResetRequest.objects.filter(email__iexact=email).delete()
    mine = Q(account=user) | (Q(email__iexact=email) if email else Q(pk__in=[]))
    BetaApplication.objects.filter(mine).delete()

    now = timezone.now()
    invited = Q(accepted_by=user) | (Q(email__iexact=email) if email else Q(pk__in=[]))
    for model in (TenantInvitation, TeamInvitation):
        rows = model.objects.filter(invited)
        rows.filter(accepted_at__isnull=True, revoked_at__isnull=True).update(revoked_at=now)
        rows.update(email="")
    TeamInvitation.objects.filter(accepted_by=user).update(full_name="")
    # The manager keeps the tenancy record they created; it no longer opens an account.
    Tenant.objects.filter(user=user).update(user=None)
    OrganizationMembership.objects.filter(user=user).update(is_active=False, updated_at=now)


def _remove(deletion, user, closing):
    """Caller holds the account and workspace locks."""
    keep_records = has_transactions(user, closing)
    AuditEvent.objects.create(
        action="account.deleted",
        resource_type=user._meta.label_lower,
        resource_id=str(user.pk),
        metadata={"records_kept": keep_records},
    )
    revoke_all(user)
    for organization in closing:
        _close_workspace(organization, user, erase=not keep_records)
    _erase_personal_data(user)
    outcome = AccountDeletion.Outcome.ANONYMISED
    if not keep_records:
        try:
            with transaction.atomic():
                User.objects.get(pk=user.pk).delete()
            outcome = AccountDeletion.Outcome.DELETED
        except (ProtectedError, RestrictedError):
            pass  # An invitation or import still names the account; anonymise it instead.
    if outcome == AccountDeletion.Outcome.ANONYMISED:
        user.username = f"deleted-{deletion.public_id}"
        user.email = ""
        user.first_name, user.last_name = "Deleted", "user"
        user.is_active = False
        user.last_login = None
        user.set_unusable_password()
        user.save()
    AccountDeletion.objects.filter(pk=deletion.pk).update(
        completed_at=timezone.now(), outcome=outcome, problem=""
    )


def _mail(recipient, subject, text):
    if recipient:
        send_account_mail(subject, text, recipient, heading=subject, paragraphs=[text])


def _mail_deleted(recipient):
    _mail(
        recipient,
        "Your Dwella account is deleted",
        "Your login and personal details have been removed from Dwella. Invoices, receipts and "
        "signed agreements stay with the property they belong to, as records must be kept.",
    )


class DeletionSerializer(serializers.Serializer):
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)
    code = serializers.RegexField(r"^[0-9]{6}$", write_only=True, required=False)
    close_workspace = serializers.BooleanField(default=False)


class AccountDeletionView(NoStoreAccountView):
    permission_classes = [IsAuthenticated]

    def get_throttles(self):
        self.throttle_scope = "account_deletion" if self.request.method == "POST" else None
        return super().get_throttles()

    def get(self, request):
        return Response(summary(request.user))

    def post(self, request):
        require_own_deletion(request.user)
        data = DeletionSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        with transaction.atomic():
            user = lock_target(request, request.user.pk)
            device = TwoFactorDevice.objects.filter(user=user, is_confirmed=True).first()
            if (
                not user.is_active
                or not user.check_password(values["password"])
                or (device and not verify_totp(device.secret, values.get("code", "")))
            ):
                raise ValidationError(
                    "Check your password and authenticator code."
                    if device
                    else "Check your password."
                )
            if open_request(user):
                raise ValidationError("Your account is already due to be deleted.")
            closing = closing_workspaces(user)
            if closing and not values["close_workspace"]:
                names = ", ".join(str(organization) for organization in closing)
                raise ValidationError(
                    {"close_workspace": f"You are the only property admin, so {names} closes too."}
                )
            if found := blockers(user, closing):
                raise ValidationError(found)
            now, email = timezone.now(), user.email
            immediate = not has_transactions(user, closing)
            wait = timedelta(0 if immediate else settings.ACCOUNT_DELETION_DAYS)
            deletion = AccountDeletion.objects.create(
                user=user, process_after=now + wait, close_workspace=bool(closing)
            )
            if immediate:
                _remove(deletion, user, closing)
            else:
                AuditEvent.objects.create(
                    actor=user,
                    action="account.deletion_requested",
                    resource_type=user._meta.label_lower,
                    resource_id=str(user.pk),
                )
        if immediate:
            _mail_deleted(email)
            return Response({"deleted": True, "scheduled_for": None})
        when = f"{timezone.localtime(deletion.process_after):%d %B %Y}"
        _mail(
            email,
            "Your Dwella account will be deleted",
            f"Your account is due to be deleted on {when}. Until then you can sign in and keep "
            "it from your account settings. If you did not ask for this, change your password.",
        )
        return Response({"deleted": False, "scheduled_for": deletion.process_after}, status=202)

    def delete(self, request):
        """Keep the account."""
        with transaction.atomic():
            user = lock_target(request, request.user.pk)
            deletion = open_request(user)
            if deletion is None:
                raise ValidationError("Your account is not due to be deleted.")
            deletion.cancelled_at = timezone.now()
            deletion.save(update_fields=["cancelled_at", "updated_at"])
            AuditEvent.objects.create(
                actor=user,
                action="account.deletion_cancelled",
                resource_type=user._meta.label_lower,
                resource_id=str(user.pk),
            )
        _mail(
            user.email,
            "Your Dwella account is staying",
            "Your account will not be deleted. You can keep using Dwella as before.",
        )
        return Response({"kept": True})


def process_due(now=None, limit=50):
    """Finish deletions whose waiting time is over. Returns (finished, held)."""
    now = now or timezone.now()
    due = AccountDeletion.objects.filter(
        process_after__lte=now,
        completed_at__isnull=True,
        cancelled_at__isnull=True,
        user__isnull=False,
    ).order_by("process_after", "pk")
    finished = held = 0
    for pk, user_id in list(due.values_list("pk", "user_id")[:limit]):
        try:
            done, email, problem = _process(pk, user_id)
        except Exception:
            # One account must not stop the others; it is tried again tomorrow.
            logger.exception("Account deletion %s failed", pk)
            held += 1
            continue
        if done:
            finished += 1
            _mail_deleted(email)
        elif problem:
            held += 1
            _mail(email, "Your Dwella account could not be deleted yet", problem)
        else:
            held += 1
    return finished, held


@transaction.atomic
def _process(pk, user_id):
    user = lock_target(None, user_id)
    deletion = AccountDeletion.objects.select_for_update().get(pk=pk)
    if deletion.completed_at or deletion.cancelled_at:
        return False, "", ""
    closing = closing_workspaces(user)
    if user.is_staff or user.is_superuser:
        found = ["Another system admin must remove a system admin account."]
    elif closing and not deletion.close_workspace:
        # They became the only admin while waiting and never agreed to close it.
        found = ["You are now the only property admin. Ask again to close the workspace too."]
    else:
        found = blockers(user, closing)
    if found:
        problem = " ".join(found)[:500]
        changed = problem != deletion.problem
        deletion.problem = problem
        deletion.save(update_fields=["problem", "updated_at"])
        return False, user.email, problem if changed else ""
    email = user.email
    _remove(deletion, user, closing)
    return True, email, ""
