
from django.conf import settings

from rest_framework.authentication import CSRFCheck
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS
from rest_framework_simplejwt.authentication import JWTAuthentication


class CookieJWTAuthentication(JWTAuthentication):

    def authenticate(self, request):

        raw_token = request.COOKIES.get(
            settings.JWT_ACCESS_COOKIE_NAME
        )

        using_cookie = raw_token is not None

        if not using_cookie:

            header = self.get_header(request)

            if header is None:
                return None

            raw_token = self.get_raw_token(header)

            if raw_token is None:
                return None

        validated_token = self.get_validated_token(raw_token)
        user = self.get_user(validated_token)

        # Enforce CSRF for cookie-based authentication only.
        if using_cookie and request.method not in SAFE_METHODS:
            self.enforce_csrf(request)

        return user, validated_token

    def enforce_csrf(self, request):

        check = CSRFCheck(lambda req: None)

        check.process_request(request)

        reason = check.process_view(
            request,
            None,
            (),
            {},
        )

        if reason:
            raise PermissionDenied(
                f"CSRF Failed: {reason}"
            )
