
import hmac
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model, authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie

from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from rest_framework_simplejwt.serializers import TokenRefreshSerializer

from .models import EmailOTP, GoogleIdentity

from .serializers import (
    ChangePasswordSerializer,
    LoginSerializer,
    ResetPasswordSerializer,
    SendOTPSerializer,
    SignupSerializer,
    ChangeUsernameSerializer,
)

from .tokens import (
    set_auth_cookies,
    clear_auth_cookies,
    blacklist_refresh_token,
    revoke_user_refresh_tokens,
)


User = get_user_model()

logger = logging.getLogger(__name__)


# --------------------------------------------------
# OTP HELPER
# --------------------------------------------------

def generate_otp_hash(email, purpose, otp):
    return salted_hmac(
        f"{email}:{purpose}",
        otp,
        secret=settings.SECRET_KEY,
    ).hexdigest()


# --------------------------------------------------
# CSRF TOKEN
# --------------------------------------------------

@ensure_csrf_cookie
def csrf_token_view(request):
    return JsonResponse({
        "csrfToken": get_token(request),
    })


# --------------------------------------------------
# GOOGLE LOGIN
# --------------------------------------------------

@method_decorator(csrf_protect, name="dispatch")
class GoogleLoginView(APIView):

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):

        credential = request.data.get("credential")

        if not credential:
            return Response(
                {
                    "success": False,
                    "message": "Google credential is required.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not settings.GOOGLE_CLIENT_ID:
            return Response(
                {
                    "success": False,
                    "message": "Google authentication is not configured.",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        # Verify Google's ID token.
        try:
            google_data = id_token.verify_oauth2_token(
                credential,
                google_requests.Request(),
                settings.GOOGLE_CLIENT_ID,
            )

        except ValueError:
            return Response(
                {
                    "success": False,
                    "message": "Invalid or expired Google credential.",
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Extract verified Google account information.
        google_sub = google_data.get("sub")
        email = google_data.get("email", "").strip().lower()
        email_verified = google_data.get("email_verified", False)

        if not google_sub or not email or not email_verified:
            return Response(
                {
                    "success": False,
                    "message": "Google account email is not verified.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Find or create the corresponding customer account.
        with transaction.atomic():

            identity = (
                GoogleIdentity.objects.select_related("user")
                .filter(google_sub=google_sub)
                .first()
            )

            if identity:

                user = identity.user

                # Ensure the Google identity still matches
                # the verified email and associated account.
                if (
                    identity.email.lower() != email
                    or user.email.lower() != email
                ):
                    return Response(
                        {
                            "success": False,
                            "message": (
                                "Google account email has changed. "
                                "Please contact support."
                            ),
                        },
                        status=status.HTTP_403_FORBIDDEN,
                    )

            else:

                # Check whether an Aura account already uses
                # this verified Google email.
                user = User.objects.filter(
                    email__iexact=email
                ).first()

                if user:

                    # Do not link a second Google account.
                    if GoogleIdentity.objects.filter(user=user).exists():
                        return Response(
                            {
                                "success": False,
                                "message": (
                                    "This account is already linked "
                                    "to another Google account."
                                ),
                            },
                            status=status.HTTP_409_CONFLICT,
                        )

                else:

                    # Generate an available username.
                    base_username = email.split("@")[0][:120] or "googleuser"
                    username = base_username

                    while User.objects.filter(
                        username__iexact=username
                    ).exists():

                        username = (
                            f"{base_username}_{secrets.token_hex(3)}"
                        )

                    # Create a normal customer account.
                    user = User.objects.create_user(
                        username=username,
                        email=email,
                    )

            # Never allow Google authentication for admin accounts.
            if user.is_staff or user.is_superuser:
                return Response(
                    {
                        "success": False,
                        "message": (
                            "Google login is not available for admin accounts."
                        ),
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )

            if not user.is_active:
                return Response(
                    {
                        "success": False,
                        "message": "This account is inactive.",
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )

            # Create the Google identity only after all checks pass.
            if not identity:
                GoogleIdentity.objects.create(
                    user=user,
                    google_sub=google_sub,
                    email=email,
                )

        # Establish JWT authentication using HttpOnly cookies.
        response = Response(
            {
                "success": True,
                "message": "Google authentication successful.",
                "data": {
                    "id": user.pk,
                    "username": user.username,
                    "email": user.email,
                    "is_staff": user.is_staff,
                    "is_superuser": user.is_superuser,
                },
            },
            status=status.HTTP_200_OK,
        )

        return set_auth_cookies(response, user)


# --------------------------------------------------
# SEND OTP
# --------------------------------------------------

@method_decorator(csrf_protect, name="dispatch")
class SendOTPView(APIView):

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):

        serializer = SendOTPSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data["email"].strip().lower()
        purpose = serializer.validated_data["purpose"]

        if purpose == "signup":

            username = serializer.validated_data["username"].strip()

            if User.objects.filter(
                username__iexact=username
            ).exists():

                return Response(
                    {
                        "username": ["This username is already taken."]
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        exists = User.objects.filter(
            email__iexact=email
        ).exists()

        if purpose == "signup" and exists:
            return Response(
                {
                    "error": "Email already registered."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if purpose == "reset" and not exists:
            return Response(
                {
                    "success": False,
                    "error": "This email is not registered.",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Allow one OTP request every 30 seconds.
        recent = EmailOTP.objects.filter(
            email__iexact=email,
            purpose=purpose,
            created_at__gte=timezone.now() - timedelta(seconds=30),
        ).exists()

        if recent:
            return Response(
                {
                    "error": "Wait 30 seconds before requesting another OTP."
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        # Generate a six-digit OTP.
        otp = f"{secrets.randbelow(1000000):06d}"

        otp_hash = generate_otp_hash(
            email,
            purpose,
            otp,
        )

        # Remove previous OTP records for this purpose.
        EmailOTP.objects.filter(
            email__iexact=email,
            purpose=purpose,
        ).delete()

        record = EmailOTP.objects.create(
            email=email,
            purpose=purpose,
            code_hash=otp_hash,
            expires_at=timezone.now() + timedelta(minutes=5),
        )

        # Prepare purpose-specific email.
        if purpose == "signup":

            subject = "Verify Your Email - Aura Fashions"

            message = (
                f"Hello {username},\n\n"
                f"Your OTP for email verification is: {otp}\n\n"
                "Use this OTP to complete your account registration.\n"
                "This OTP expires in 5 minutes.\n\n"
                "If you did not request this, please ignore this email.\n\n"
                "Regards,\n"
                "Aura Fashions"
            )

        else:

            subject = "Password Reset OTP - Aura Fashions"

            message = (
                f"Your OTP to reset your Aura Fashions account password "
                f"is: {otp}\n\n"
                "Enter this OTP to continue resetting your password.\n"
                "This OTP expires in 5 minutes.\n\n"
                "If you did not request a password reset, "
                "please ignore this email.\n\n"
                "Regards,\n"
                "Aura Fashions"
            )

        try:

            send_mail(
                subject,
                message,
                settings.DEFAULT_FROM_EMAIL,
                [email],
                fail_silently=False,
            )

        except Exception:

            logger.exception("Failed to send OTP email.")

            record.delete()

            return Response(
                {
                    "error": "Unable to send OTP. Please try again."
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        if purpose == "signup":
            response_message = "Email verification OTP sent successfully."
        else:
            response_message = "Password reset OTP sent successfully."

        return Response(
            {
                "success": True,
                "purpose": purpose,
                "message": response_message,
            },
            status=status.HTTP_200_OK,
        )


# --------------------------------------------------
# SIGNUP
# --------------------------------------------------

@method_decorator(csrf_protect, name="dispatch")
class SignupView(APIView):

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):

        serializer = SignupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        email = data["email"].strip().lower()
        username = data["username"].strip()
        password = data["password"]
        otp = data["otp"]

        with transaction.atomic():

            record = (
                EmailOTP.objects.select_for_update()
                .filter(
                    email__iexact=email,
                    purpose="signup",
                )
                .order_by("-created_at")
                .first()
            )

            if not record:
                return Response(
                    {
                        "success": False,
                        "error": "OTP not found. Request a new OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if record.expires_at <= timezone.now():
                return Response(
                    {
                        "error": "OTP expired. Request a new OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if record.attempts >= 5:
                return Response(
                    {
                        "error": "Too many attempts. Request a new OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Confirm that the submitted OTP is the verified OTP.
            expected = generate_otp_hash(
                email,
                "signup",
                otp,
            )

            if not hmac.compare_digest(
                record.code_hash,
                expected,
            ):

                record.attempts += 1
                record.save(update_fields=["attempts"])

                return Response(
                    {
                        "error": "Invalid OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if User.objects.filter(
                email__iexact=email
            ).exists():

                return Response(
                    {
                        "error": "Email already registered."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if User.objects.filter(
                username__iexact=username
            ).exists():

                return Response(
                    {
                        "error": "Username already taken."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                validate_password(password)

            except DjangoValidationError as exc:
                return Response(
                    {
                        "error": list(exc.messages)
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            # Create customer account.
            user = User.objects.create_user(
                username=username,
                email=email,
                password=password,
            )

            # Consume the OTP after successful registration.
            record.delete()

        response = Response(
            {
                "success": True,
                "message": "Account created successfully.",
                "data": {
                    "id": user.id,
                    "username": user.username,
                    "email": user.email,
                },
            },
            status=status.HTTP_201_CREATED,
        )

        return set_auth_cookies(response, user)


# --------------------------------------------------
# LOGIN
# --------------------------------------------------

@method_decorator(csrf_protect, name="dispatch")
class LoginView(APIView):

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):

        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        identifier = serializer.validated_data["identifier"]
        password = serializer.validated_data["password"]

        # Support email or username login.
        user = User.objects.filter(
            email__iexact=identifier
        ).first()

        username = user.get_username() if user else identifier

        user = authenticate(
            request,
            username=username,
            password=password,
        )

        if user is None:
            return Response(
                {
                    "success": False,
                    "message": "Invalid login credentials.",
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )

        if not user.is_active:
            return Response(
                {
                    "success": False,
                    "message": "This account is inactive.",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        response = Response(
            {
                "success": True,
                "message": "Login successful.",
                "data": {
                    "id": user.id,
                    "username": user.username,
                    "email": user.email,
                },
            },
            status=status.HTTP_200_OK,
        )

        return set_auth_cookies(response, user)


# --------------------------------------------------
# REFRESH ACCESS TOKEN
# --------------------------------------------------

@method_decorator(csrf_protect, name="dispatch")
class TokenRefreshCookieView(APIView):

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):

        raw_refresh = request.COOKIES.get(
            settings.JWT_REFRESH_COOKIE_NAME
        )

        if not raw_refresh:

            response = Response(
                {
                    "success": False,
                    "message": "Refresh token is missing.",
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )

            return clear_auth_cookies(response)

        serializer = TokenRefreshSerializer(
            data={
                "refresh": raw_refresh,
            }
        )

        try:
            serializer.is_valid(raise_exception=True)

        except DRFValidationError:

            response = Response(
                {
                    "success": False,
                    "message": (
                        "Refresh token is invalid or expired. "
                        "Please log in again."
                    ),
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )

            return clear_auth_cookies(response)

        data = serializer.validated_data

        response = Response(
            {
                "success": True,
                "message": "Token refreshed successfully.",
            },
            status=status.HTTP_200_OK,
        )

        # Set the new access token.
        response.set_cookie(
            key=settings.JWT_ACCESS_COOKIE_NAME,
            value=data["access"],
            max_age=settings.JWT_ACCESS_COOKIE_MAX_AGE,
            httponly=settings.JWT_COOKIE_HTTPONLY,
            secure=settings.JWT_COOKIE_SECURE,
            samesite=settings.JWT_COOKIE_SAMESITE,
            path=settings.JWT_ACCESS_COOKIE_PATH,
        )

        # Set rotated refresh token when rotation is enabled.
        if "refresh" in data:

            response.set_cookie(
                key=settings.JWT_REFRESH_COOKIE_NAME,
                value=data["refresh"],
                max_age=settings.JWT_REFRESH_COOKIE_MAX_AGE,
                httponly=settings.JWT_COOKIE_HTTPONLY,
                secure=settings.JWT_COOKIE_SECURE,
                samesite=settings.JWT_COOKIE_SAMESITE,
                path=settings.JWT_REFRESH_COOKIE_PATH,
            )

        return response


# --------------------------------------------------
# RESET PASSWORD
# --------------------------------------------------

@method_decorator(csrf_protect, name="dispatch")
class ResetPasswordView(APIView):

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):

        serializer = ResetPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data

        email = data["email"].strip().lower()
        otp = data["otp"]
        password = data["password"]

        with transaction.atomic():

            record = (
                EmailOTP.objects.select_for_update()
                .filter(
                    email__iexact=email,
                    purpose="reset",
                )
                .order_by("-created_at")
                .first()
            )

            if not record:
                return Response(
                    {
                        "success": False,
                        "error": "OTP not found. Request a new OTP.",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if record.expires_at <= timezone.now():
                return Response(
                    {
                        "error": "OTP expired. Request a new OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if record.attempts >= 5:
                return Response(
                    {
                        "error": "Too many attempts. Request a new OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            expected = generate_otp_hash(
                email,
                "reset",
                otp,
            )

            if not hmac.compare_digest(
                record.code_hash,
                expected,
            ):

                record.attempts += 1
                record.save(update_fields=["attempts"])

                return Response(
                    {
                        "error": "Invalid OTP."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            user = User.objects.select_for_update().filter(
                email__iexact=email
            ).first()

            if not user:
                return Response(
                    {
                        "error": "Unable to reset this account."
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                validate_password(password, user=user)

            except DjangoValidationError as exc:
                return Response(
                    {
                        "error": list(exc.messages)
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            user.set_password(password)
            user.save(update_fields=["password"])

            # Consume the reset OTP.
            record.delete()

            # Revoke all outstanding refresh tokens.
            revoke_user_refresh_tokens(user)

        response = Response(
            {
                "success": True,
                "message": (
                    "Password reset successfully. Please sign in again."
                ),
            },
            status=status.HTTP_200_OK,
        )

        return clear_auth_cookies(response)


# --------------------------------------------------
# LOGOUT
# --------------------------------------------------

@method_decorator(csrf_protect, name="dispatch")
class LogoutView(APIView):

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):

        raw_refresh = request.COOKIES.get(
            settings.JWT_REFRESH_COOKIE_NAME
        )

        blacklist_refresh_token(raw_refresh)

        response = Response(
            {
                "success": True,
                "message": "Logged out successfully.",
            },
            status=status.HTTP_200_OK,
        )

        return clear_auth_cookies(response)


# --------------------------------------------------
# CURRENT USER
# --------------------------------------------------

class MeView(APIView):

    permission_classes = [IsAuthenticated]

    def get(self, request):

        user = request.user

        return Response(
            {
                "success": True,
                "data": {
                    "id": user.pk,
                    "username": user.username,
                    "email": user.email,
                    "is_active": user.is_active,
                    "is_staff": user.is_staff,
                    "is_superuser": user.is_superuser,
                },
            },
            status=status.HTTP_200_OK,
        )


# --------------------------------------------------
# CHANGE PASSWORD
# --------------------------------------------------
@method_decorator(csrf_protect, name="dispatch")
class ChangePasswordView(APIView):

    permission_classes = [IsAuthenticated]

    def post(self, request):

        serializer = ChangePasswordSerializer(
            data=request.data,
            context={
                "request": request,
            },
        )

        serializer.is_valid(raise_exception=True)

        user = request.user

        user.set_password(
            serializer.validated_data["new_password"]
        )

        user.save(update_fields=["password"])

        # Revoke all outstanding refresh tokens.
        revoke_user_refresh_tokens(user)

        response = Response(
            {
                "success": True,
                "message": (
                    "Password changed successfully. Please sign in again."
                ),
                "data": None,
            },
            status=status.HTTP_200_OK,
        )

        return clear_auth_cookies(response)


# --------------------------------------------------
# CHANGE USERNAME
# --------------------------------------------------
@method_decorator(csrf_protect, name="dispatch")
class ChangeUsernameView(APIView):

    permission_classes = [IsAuthenticated]

    def post(self, request):

        serializer = ChangeUsernameSerializer(
            data=request.data,
            context={
                "request": request,
            },
        )

        serializer.is_valid(raise_exception=True)

        username = serializer.validated_data["username"]

        with transaction.atomic():

            # Lock the account while updating its username.
            user = User.objects.select_for_update().get(
                pk=request.user.pk
            )

            user.username = username
            user.save(update_fields=["username"])

        return Response(
            {
                "success": True,
                "message": "Username updated successfully.",
                "data": {
                    "id": user.pk,
                    "username": user.username,
                    "email": user.email,
                },
            },
            status=status.HTTP_200_OK,
        )