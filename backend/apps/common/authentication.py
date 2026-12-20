from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .workspaces import resolve_workspace


class WorkspaceAuthenticationMixin:
    def authenticate(self, request):
        result = super().authenticate(request)
        if result:
            from apps.accounts.admin_mfa import require_enrollment

            require_enrollment(request, result[0])
            resolve_workspace(request, user=result[0], required=False)
        return result


class WorkspaceSessionAuthentication(WorkspaceAuthenticationMixin, SessionAuthentication):
    pass


class WorkspaceTokenAuthentication(WorkspaceAuthenticationMixin, TokenAuthentication):
    def authenticate_credentials(self, key):
        from apps.accounts.sessions import find_session

        session = find_session(key)
        if session is None:
            # Sign-ins from before per-device sessions still use the shared token.
            return super().authenticate_credentials(key)
        if not session.user.is_active:
            raise AuthenticationFailed("User inactive or deleted.")
        return session.user, session
