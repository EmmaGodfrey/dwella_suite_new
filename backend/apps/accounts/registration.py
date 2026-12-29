from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit.runtime_settings import runtime_settings

from .security import is_disposable_email, normalize_email
from .terms import TERMS_VERSION, check_terms, record_terms
from .views import issue_auth_response

User = get_user_model()
UNAVAILABLE = (
    "Unable to create an account with these details. Try signing in or resetting your password."
)


class RegistrationSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    email = serializers.EmailField(max_length=150)
    password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=128)
    terms_version = serializers.CharField(
        max_length=20, required=False, allow_blank=True, allow_null=True
    )

    def validate_email(self, value):
        value = normalize_email(value)
        if is_disposable_email(value):
            raise serializers.ValidationError("Use a permanent email address.")
        return value

    def validate(self, attrs):
        check_terms(attrs.get("terms_version"))
        candidate = User(
            username=attrs["email"],
            email=attrs["email"],
            first_name=attrs["first_name"],
            last_name=attrs["last_name"],
        )
        try:
            validate_password(attrs["password"], user=candidate)
        except DjangoValidationError as error:
            raise serializers.ValidationError({"password": error.messages}) from error
        return attrs


class RegistrationView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "registration"

    def get_throttles(self):
        # Availability checks on sign-in must not consume account creation attempts.
        self.throttle_scope = "registration" if self.request.method == "POST" else None
        return super().get_throttles()

    def get(self, request):
        config = runtime_settings()
        return Response({
            "open": config["beta_registration_open"], "beta_open_date": config["beta_open_date"],
            "terms_version": TERMS_VERSION,
        }, headers={"Cache-Control": "no-store"})

    def post(self, request):
        config = runtime_settings()
        if not config["beta_registration_open"]:
            return Response(
                {"detail": "Registration is not open yet."}, status=403
            )
        serializer = RegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        terms_version = data.pop("terms_version")
        if User.objects.filter(email__iexact=data["email"]).exists():
            return Response({"detail": UNAVAILABLE}, status=400)
        try:
            with transaction.atomic():
                user = User.objects.create_user(username=data["email"], **data)
                record_terms(user, terms_version)
                from .access_state import require_new_account_verification

                require_new_account_verification(user)
        except IntegrityError:
            return Response({"detail": UNAVAILABLE}, status=400)
        response = issue_auth_response(user, request)
        from .email_verification import send_verification

        response.data["verification_delivery"] = send_verification(request, user)
        return response
