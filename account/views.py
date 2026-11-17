import hmac
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import (
    authenticate,
    get_user_model,
    login,
    logout,
    update_session_auth_hash,
)
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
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
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import EmailOTP, GoogleIdentity
from .serializers import (
    ChangePasswordSerializer,
    LoginSerializer,
    ResetPasswordSerializer,
    SendOTPSerializer,
    SignupSerializer,
    VerifyOTPSerializer,
)

User = get_user_model()


@ensure_csrf_cookie
def csrf_token_view(request):
    return JsonResponse({"csrfToken": get_token(request)})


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
                status=400,
            )

        if not settings.GOOGLE_CLIENT_ID:
            return Response(
                {
                    "success": False,
                    "message": "Google authentication is not configured.",
                },
                status=503,
            )

        # 1. Verify Google's ID token.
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
                status=401,
            )

        # 2. Read verified identity information.
        google_sub = google_data.get("sub")
        email = google_data.get("email", "").strip().lower()
        email_verified = google_data.get("email_verified", False)

        if not google_sub or not email or not email_verified:
            return Response(
                {
                    "success": False,
                    "message": "Google account email is not verified.",
                },
                status=400,
            )

        # 3. Find or create the corresponding Django user.
        try:
            with transaction.atomic():

                identity = (
                    GoogleIdentity.objects.select_related("user")
                    .filter(google_sub=google_sub)
                    .first()
                )

                if identity:
                    user = identity.user

                    # Google account must still correspond to
                    # the same verified email.
                    if identity.email.lower() != email:
                        return Response(
                            {
                                "success": False,
                                "message": (
                                    "Google account email has changed. "
                                    "Please contact support."
                                ),
                            },
                            status=403,
                        )

                else:
                    # Check whether an existing Aura account
                    # already uses this verified email.
                    user = User.objects.filter(email__iexact=email).first()

                    if user:
                        # Do not silently attach a second Google
                        # account to an already linked user.
                        if GoogleIdentity.objects.filter(user=user).exists():
                            return Response(
                                {
                                    "success": False,
                                    "message": (
                                        "This account is already "
                                        "linked to another Google account."
                                    ),
                                },
                                status=409,
                            )

                    else:
                        # Generate an available username.
                        base_username = email.split("@")[0][:120] or "googleuser"

                        username = base_username

                        while User.objects.filter(username__iexact=username).exists():
                            username = f"{base_username}_{secrets.token_hex(3)}"

                        # Google-verified email is sufficient
                        # for Google-based account registration.
                        user = User.objects.create_user(
                            username=username,
                            email=email,
                        )

                    GoogleIdentity.objects.create(
                        user=user,
                        google_sub=google_sub,
                        email=email,
                    )

                if not user.is_active:
                    return Response(
                        {
                            "success": False,
                            "message": "This account is inactive.",
                        },
                        status=403,
                    )

                # 4. Establish Django session.
                login(
                    request,
                    user,
                    backend="django.contrib.auth.backends.ModelBackend",
                )

        except Exception:
            # Log the actual exception on the server in production.
            raise

        # 5. Return the authenticated Django user.
        return Response(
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
            status=200,
        )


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

            if User.objects.filter(username__iexact=username).exists():
                return Response(
                    {"username": ["This username is already taken."]},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        exists = User.objects.filter(email__iexact=email).exists()

        if purpose == "signup" and exists:
            return Response(
                {"error": "Email already registered."},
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
                {"error": "Wait 30 seconds before requesting another OTP."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        otp = f"{secrets.randbelow(1000000):06d}"

        # Store the OTP hashed, not as plain text.
        from django.utils.crypto import salted_hmac

        otp_hash = salted_hmac(
            f"{email}:{purpose}",
            otp,
            secret=settings.SECRET_KEY,
        ).hexdigest()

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

        elif purpose == "reset":
            subject = "Password Reset OTP - Aura Fashions"
            message = (
                f"Your OTP to reset your Aura Fashions account password is: {otp}\n\n"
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
            record.delete()
            return Response(
                {"error": "Unable to send OTP. Please try again."},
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


class VerifyOTPView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = VerifyOTPSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        email = serializer.validated_data["email"].strip().lower()
        purpose = serializer.validated_data["purpose"]
        otp = serializer.validated_data["otp"]

        record = (
            EmailOTP.objects.filter(
                email__iexact=email,
                purpose=purpose,
            )
            .order_by("-created_at")
            .first()
        )

        if not record:
            return Response(
                {"error": "OTP not found. Request a new OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if record.expires_at <= timezone.now():
            return Response(
                {"error": "OTP expired. Request a new OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if record.attempts >= 5:
            return Response(
                {"error": "Too many attempts. Request a new OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from django.utils.crypto import salted_hmac
        import hmac

        expected = salted_hmac(
            f"{email}:{purpose}",
            otp,
            secret=settings.SECRET_KEY,
        ).hexdigest()

        if not hmac.compare_digest(record.code_hash, expected):
            record.attempts += 1
            record.save(update_fields=["attempts"])

            return Response(
                {"error": "Invalid OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record.verified_at = timezone.now()
        record.save(update_fields=["verified_at"])

        return Response(
            {
                "success": True,
                "message": "Email verified successfully.",
            }
        )


class SignupView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = SignupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data
        email = data["email"].strip().lower()
        username = data["username"]
        password = data["password"]
        otp = data["otp"]

        record = (
            EmailOTP.objects.filter(
                email__iexact=email,
                purpose="signup",
            )
            .order_by("-created_at")
            .first()
        )

        if not record or not record.verified_at:
            return Response(
                {"error": "Verify your email first."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if record.expires_at <= timezone.now():
            return Response(
                {"error": "OTP expired. Request a new OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Check that the submitted OTP matches the verified OTP.
        from django.utils.crypto import salted_hmac
        import hmac

        expected = salted_hmac(
            f"{email}:signup",
            otp,
            secret=settings.SECRET_KEY,
        ).hexdigest()

        if not hmac.compare_digest(record.code_hash, expected):
            return Response(
                {"error": "Invalid OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if User.objects.filter(email__iexact=email).exists():
            return Response(
                {"error": "Email already registered."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if User.objects.filter(username__iexact=username).exists():
            return Response(
                {"error": "Username already taken."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            validate_password(password)
        except ValidationError as exc:
            return Response(
                {"error": list(exc.messages)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = User.objects.create_user(
            username=username, email=email, password=password
        )

        record.delete()

        response = Response(
            {
                "success": True,
                "message": "Account created successfully.",
                "data": {
                    "id": user.pk,
                    "username": user.username,
                    "email": user.email,
                },
            }
        )

        login(request, user, backend="django.contrib.auth.backends.ModelBackend")

        return response


@method_decorator(csrf_protect, name="dispatch")
class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        identifier = serializer.validated_data["identifier"]
        password = serializer.validated_data["password"]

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

        login(request, user)

        return Response(
            {
                "success": True,
                "message": "Login successful.",
                "data": {
                    "id": user.id,
                    "username": user.username,
                    "email": user.email,
                    "is_staff": user.is_staff,
                    "is_superuser": user.is_superuser,
                },
            },
            status=status.HTTP_200_OK,
        )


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

        record = (
            EmailOTP.objects.filter(
                email__iexact=email,
                purpose="reset",
            )
            .order_by("-created_at")
            .first()
        )

        if not record or not record.verified_at:
            return Response(
                {"error": "Verify your OTP first."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if record.expires_at <= timezone.now():
            return Response(
                {"error": "OTP expired. Request a new OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from django.utils.crypto import salted_hmac
        import hmac

        expected = salted_hmac(
            f"{email}:reset",
            otp,
            secret=settings.SECRET_KEY,
        ).hexdigest()

        if not hmac.compare_digest(record.code_hash, expected):
            return Response(
                {"error": "Invalid OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = User.objects.filter(email__iexact=email).first()

        if not user:
            return Response(
                {"error": "Unable to reset this account."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            validate_password(password, user=user)
        except ValidationError as exc:
            return Response(
                {"error": list(exc.messages)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user.set_password(password)
        user.save(update_fields=["password"])
        record.delete()

        return Response(
            {
                "success": True,
                "message": "Password reset successfully. Please sign in.",
            }
        )


class LogoutView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        logout(request)

        return Response(
            {
                "success": True,
                "message": "Logout successful.",
            },
            status=status.HTTP_200_OK,
        )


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
            }
        )


class ChangePasswordView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ChangePasswordSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)

        user = request.user
        user.set_password(serializer.validated_data["new_password"])
        user.save(update_fields=["password"])

        # Preserve the login if Django session authentication is used.
        update_session_auth_hash(request, user)

        return Response(
            {
                "success": True,
                "message": "Password changed successfully.",
                "data": None,
            }
        )
