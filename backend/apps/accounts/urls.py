from django.urls import path

from apps.organizations.team_invitations import (
    TeamInvitationAcceptView,
    TeamInvitationPreviewView,
)

from .deletion import AccountDeletionView
from .email_verification import EmailVerificationConfirmView, EmailVerificationView
from .invitations import InvitationAcceptView, InvitationPreviewView
from .page_guides import PageGuidesView
from .registration import RegistrationView
from .sessions import PushTokenView, SessionsView, SessionView
from .tours import GuidedTourView
from .uat import UatChecklistView, UatExportView, UatResultView
from .views import (
    CurrentUserAvatarView,
    CurrentUserView,
    HandyAgentConfigView,
    HandyAgentTokenView,
    IdentityVerificationSubmitView,
    LoginView,
    LogoutView,
    PasswordResetConfirmView,
    PasswordResetRequestView,
    TwoFactorDisableView,
    TwoFactorLoginVerifyView,
    TwoFactorSetupVerifyView,
    TwoFactorSetupView,
)

app_name = "accounts"

urlpatterns = [
    path("uat/", UatChecklistView.as_view()),
    path("uat/export/", UatExportView.as_view()),
    path("uat/results/<str:case_id>/", UatResultView.as_view()),
    path("guided-tour/", GuidedTourView.as_view(), name="guided-tour"),
    path("page-guides/", PageGuidesView.as_view(), name="page-guides"),
    path("invitations/preview/", InvitationPreviewView.as_view(), name="invitation-preview"),
    path("invitations/accept/", InvitationAcceptView.as_view(), name="invitation-accept"),
    path(
        "team-invitations/preview/",
        TeamInvitationPreviewView.as_view(),
        name="team-invitation-preview",
    ),
    path(
        "team-invitations/accept/",
        TeamInvitationAcceptView.as_view(),
        name="team-invitation-accept",
    ),
    path("email-verification/", EmailVerificationView.as_view(), name="email-verification"),
    path(
        "email-verification/confirm/",
        EmailVerificationConfirmView.as_view(),
        name="email-verification-confirm",
    ),
    path("handy-agent/config/", HandyAgentConfigView.as_view(), name="handy-agent-config"),
    path("sessions/", SessionsView.as_view(), name="sessions"),
    path("sessions/push/", PushTokenView.as_view(), name="session-push"),
    path("sessions/<uuid:public_id>/", SessionView.as_view(), name="session"),
    path("deletion/", AccountDeletionView.as_view(), name="deletion"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("register/", RegistrationView.as_view(), name="register"),
    path("login/", LoginView.as_view(), name="login"),
    path("login/2fa/", TwoFactorLoginVerifyView.as_view(), name="login-2fa"),
    path("me/", CurrentUserView.as_view(), name="me"),
    path("me/avatar/", CurrentUserAvatarView.as_view(), name="me-avatar"),
    path("me/verification/", IdentityVerificationSubmitView.as_view(), name="me-verification"),
    path("handy-agent/token/", HandyAgentTokenView.as_view(), name="handy-agent-token"),
    path("password-reset/", PasswordResetRequestView.as_view(), name="password-reset"),
    path(
        "password-reset/confirm/",
        PasswordResetConfirmView.as_view(),
        name="password-reset-confirm",
    ),
    path("2fa/setup/", TwoFactorSetupView.as_view(), name="2fa-setup"),
    path("2fa/verify/", TwoFactorSetupVerifyView.as_view(), name="2fa-verify"),
    path("2fa/disable/", TwoFactorDisableView.as_view(), name="2fa-disable"),
]
