from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from user.models import ContactMessage


# Create your models here.
class Coupon(models.Model):
    DISCOUNT_TYPES = [
        ("percentage", "Percentage"),
        ("fixed", "Fixed Amount"),
    ]

    code = models.CharField(max_length=50, unique=True)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)

    discount_type = models.CharField(
        max_length=20,
        choices=DISCOUNT_TYPES,
    )
    discount_value = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    min_order_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
    )
    max_discount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )

    start_date = models.DateTimeField()
    end_date = models.DateTimeField()

    usage_limit = models.PositiveIntegerField(
        null=True,
        blank=True,
    )
    usage_limit_per_user = models.PositiveIntegerField(default=1)

    first_order_only = models.BooleanField(default=False)

    is_active = models.BooleanField(default=True)
    is_public = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)

    def clean(self):
        if self.start_date and self.end_date:
            if self.end_date <= self.start_date:
                raise ValidationError(
                    {"end_date": "End date must be after the start date."}
                )

        if self.discount_value is not None and self.discount_value <= 0:
            raise ValidationError(
                {"discount_value": "Discount value must be greater than zero."}
            )

        if self.discount_type == "percentage":
            if self.discount_value > 100:
                raise ValidationError(
                    {"discount_value": "Percentage discount cannot exceed 100."}
                )

        if self.max_discount is not None and self.max_discount <= 0:
            raise ValidationError(
                {"max_discount": "Maximum discount must be greater than zero."}
            )


class CouponUsage(models.Model):
    coupon = models.ForeignKey(
        Coupon,
        on_delete=models.PROTECT,
        related_name="usages",
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="coupon_usages",
    )

    order = models.OneToOneField(
        "user.Order",  # Change this if your Order model is in another app.
        on_delete=models.PROTECT,
        related_name="coupon_usage",
    )

    discount_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    used_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-used_at"]

    def __str__(self):
        return f"{self.coupon.code} - {self.user}"


class ContactReply(models.Model):

    contact = models.ForeignKey(
        ContactMessage,
        on_delete=models.CASCADE,
        related_name="replies",
    )

    admin = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="contact_replies",
    )

    message = models.TextField(max_length=10000)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"Reply to Contact #{self.contact_id}"
