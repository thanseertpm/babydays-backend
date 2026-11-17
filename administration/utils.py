from decimal import Decimal, ROUND_HALF_UP
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import Coupon, CouponUsage

MONEY = Decimal("0.01")


def calculate_coupon_discount(coupon, user, subtotal):
    subtotal = Decimal(str(subtotal))
    now = timezone.now()

    if not coupon.is_active:
        raise ValidationError("This coupon is no longer active.")

    if coupon.start_date > now:
        raise ValidationError("This coupon is not available yet.")

    if coupon.end_date < now:
        raise ValidationError("This coupon has expired.")

    if subtotal < coupon.min_order_amount:
        raise ValidationError(
            f"Minimum order amount is ₹{coupon.min_order_amount}."
        )

    total_used = CouponUsage.objects.filter(coupon=coupon).count()

    if coupon.usage_limit is not None:
        if total_used >= coupon.usage_limit:
            raise ValidationError("This coupon usage limit has been reached.")

    user_used = CouponUsage.objects.filter(
        coupon=coupon,
        user=user,
    ).count()

    if user_used >= coupon.usage_limit_per_user:
        raise ValidationError(
            "You have already used this coupon the maximum number of times."
        )

    if coupon.first_order_only:
        from user.models import Order

        has_previous_order = (
            Order.objects.filter(user=user)
            .exclude(status="cancelled")
            .exists()
        )

        if has_previous_order:
            raise ValidationError(
                "This coupon is only available on your first order."
            )

    if coupon.discount_type == "percentage":
        discount = subtotal * coupon.discount_value / Decimal("100")

        if coupon.max_discount is not None:
            discount = min(discount, coupon.max_discount)

    else:
        discount = coupon.discount_value

    discount = min(discount, subtotal)

    return discount.quantize(MONEY, rounding=ROUND_HALF_UP)