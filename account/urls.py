
from django.urls import path

from .views import (
    GoogleLoginView,
    SignupView,
    LoginView,
    SendOTPView,
    ResetPasswordView,
    LogoutView,
    MeView,
    ChangePasswordView,
    ChangeUsernameView,
    TokenRefreshCookieView,
    csrf_token_view,
)

urlpatterns = [
    path("google/", GoogleLoginView.as_view(), name="google-login"),
    path("csrf/", csrf_token_view, name="csrf-token"),

    path("signup/", SignupView.as_view(), name="signup"),
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("token/refresh/", TokenRefreshCookieView.as_view(), name="token-refresh"),
    path("me/", MeView.as_view(), name="current-user"),

    path("otp/send/", SendOTPView.as_view(), name="send-otp"),
    path("password/reset/", ResetPasswordView.as_view(), name="password-reset"),
    path("password/change/", ChangePasswordView.as_view(), name="change-password"),
    path("username/change/",ChangeUsernameView.as_view(),name="change-username"),
]
