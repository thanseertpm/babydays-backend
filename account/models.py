from django.db import models
from django.conf import settings


class EmailOTP(models.Model):
    PURPOSE_CHOICES = [
        ("signup", "Signup"),
        ("reset", "Password Reset"),
    ]

    email = models.EmailField(db_index=True)
    purpose = models.CharField(
        max_length=10,
        choices=PURPOSE_CHOICES,
    )
    code_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    verified_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        indexes = [
            models.Index(fields=["email", "purpose"]),
        ]


class GoogleIdentity(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="google_identity",
    )

    google_sub = models.CharField(
        max_length=255,
        unique=True,
    )

    email = models.EmailField()

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.email} - Google"
