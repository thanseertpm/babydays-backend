from django.urls import path

from .views import (
    GoogleLoginView,
    SignupView,
    LoginView,
    SendOTPView,
    VerifyOTPView,
    ResetPasswordView,
    LogoutView,
    MeView,
    ChangePasswordView,
    csrf_token_view,
)

urlpatterns = [
    path("google/", GoogleLoginView.as_view(), name="google-login"),
    path("csrf/", csrf_token_view, name="csrf-token"),
    path("password/change/", ChangePasswordView.as_view(), name="change-password"),
    path("signup/", SignupView.as_view(), name="signup"),
    path("login/", LoginView.as_view(), name="login"),
    path("otp/send/", SendOTPView.as_view(), name="send-otp"),
    path("otp/verify/", VerifyOTPView.as_view(), name="verify-otp"),
    path("password/reset/", ResetPasswordView.as_view(), name="password-reset"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("me/", MeView.as_view(), name="current-user"),
]
