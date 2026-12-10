import hmac
import hashlib
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urljoin

import razorpay

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

from .emails import send_order_notification_email

from rest_framework.exceptions import ValidationError

from administration.models import Coupon, CouponUsage
from administration.utils import calculate_coupon_discount

from catalog.models import ProductVariant

from .models import (
    CheckoutSession,
    Address,
    CartItem,
    Order,
    OrderItem,
    PaymentAttempt,
)

MONEY = Decimal("0.01")


def get_razorpay_client():
    if not settings.RAZORPAY_KEY_ID:
        raise ImproperlyConfigured("RAZORPAY_KEY_ID is not configured.")

    if not settings.RAZORPAY_KEY_SECRET:
        raise ImproperlyConfigured("RAZORPAY_KEY_SECRET is not configured.")

    return razorpay.Client(
        auth=(
            settings.RAZORPAY_KEY_ID,
            settings.RAZORPAY_KEY_SECRET,
        )
    )


def amount_to_paise(amount):
    amount = Decimal(str(amount)).quantize(
        MONEY,
        rounding=ROUND_HALF_UP,
    )

    return int(amount * 100)


def get_checkout_quote(session, user, coupon_code=""):
    """
    Must be called inside transaction.atomic().
    Locks the product variants and coupon while calculating the quote.
    """

    checkout_items = list(
        session.items.select_related(
            "variant",
            "variant__product",
        ).order_by("pk")
    )

    if not checkout_items:
        raise ValidationError("Your checkout session is empty.")

    variant_ids = sorted({item.variant_id for item in checkout_items})

    variants = {
        variant.pk: variant
        for variant in ProductVariant.objects.select_for_update()
        .filter(pk__in=variant_ids)
        .select_related("product")
        .order_by("pk")
    }

    subtotal = Decimal("0.00")

    for item in checkout_items:
        variant = variants.get(item.variant_id)

        if variant is None or not variant.is_available or not variant.product.is_active:
            raise ValidationError(f"{item.variant.product.title} is unavailable.")

        if item.quantity > variant.stock:
            raise ValidationError(
                f"Only {variant.stock} units are available for "
                f"{variant.product.title}."
            )

        if variant.price != item.unit_price or variant.mrp != item.mrp:
            raise ValidationError(
                f"The price of {variant.product.title} has changed. "
                "Please restart checkout."
            )

        subtotal += item.unit_price * item.quantity

    coupon = None
    coupon_discount = Decimal("0.00")

    if coupon_code:
        coupon = (
            Coupon.objects.select_for_update()
            .filter(code=coupon_code.strip().upper())
            .first()
        )

        if not coupon:
            raise ValidationError("Invalid coupon code.")

        coupon_discount = calculate_coupon_discount(
            coupon=coupon,
            user=user,
            subtotal=subtotal,
        )

    discounted_subtotal = subtotal - coupon_discount

    shipping_fee = (
        Decimal("0.00")
        if discounted_subtotal > Decimal("999.00")
        else Decimal("100.00")
    )

    total = discounted_subtotal + shipping_fee

    return {
        "items": checkout_items,
        "variants": variants,
        "subtotal": subtotal,
        "coupon": coupon,
        "coupon_discount": coupon_discount,
        "shipping_fee": shipping_fee,
        "total": total,
    }


def address_snapshot(address):
    return {
        "full_name": address.full_name,
        "phone": address.phone,
        "address_line1": address.address_line1,
        "address_line2": address.address_line2,
        "landmark": address.landmark,
        "city": address.city,
        "state": address.state,
        "postal_code": address.postal_code,
        "country": address.country,
    }


def create_razorpay_order(
    *,
    user,
    session_id,
    address_id,
    coupon_code="",
):
    client = get_razorpay_client()

    with transaction.atomic():

        session = CheckoutSession.objects.select_for_update().get(
            pk=session_id,
            user=user,
        )

        if session.status != CheckoutSession.Status.PENDING:
            raise ValidationError("This checkout session has already been processed.")

        if session.is_expired:
            session.status = CheckoutSession.Status.EXPIRED
            session.save(update_fields=["status", "updated_at"])

            raise ValidationError(
                "Your checkout session has expired. Please checkout again."
            )

        address = Address.objects.get(
            pk=address_id,
            user=user,
        )

        # Reuse an existing active attempt for this same checkout selection.
        existing = (
            PaymentAttempt.objects.filter(
                checkout_session=session,
                user=user,
                status="created",
                address_id=address.pk,
                coupon_code=coupon_code.strip().upper(),
            )
            .order_by("-created_at")
            .first()
        )

        if existing:
            return {
                "attempt": existing,
                "reused": True,
            }

        quote = get_checkout_quote(
            session,
            user,
            coupon_code,
        )

        amount_paise = amount_to_paise(quote["total"])

        if amount_paise <= 0:
            raise ValidationError("Invalid payment amount.")

        razorpay_order = client.order.create(
            data={
                "amount": amount_paise,
                "currency": "INR",
                "receipt": f"checkout-{str(session.pk)[:30]}",
                "notes": {
                    "user_id": str(user.pk),
                    "checkout_session_id": str(session.pk),
                },
            }
        )

        attempt = PaymentAttempt.objects.create(
            checkout_session=session,
            user=user,
            amount_paise=amount_paise,
            currency="INR",
            razorpay_order_id=razorpay_order["id"],
            address_id=address.pk,
            address_snapshot=address_snapshot(address),
            coupon_code=(quote["coupon"].code if quote["coupon"] else ""),
            coupon_id=(quote["coupon"].pk if quote["coupon"] else None),
            subtotal=quote["subtotal"],
            shipping_fee=quote["shipping_fee"],
            coupon_discount=quote["coupon_discount"],
            coupon_name=(quote["coupon"].name if quote["coupon"] else ""),
            discount_type=(quote["coupon"].discount_type if quote["coupon"] else ""),
            discount_value=(
                quote["coupon"].discount_value if quote["coupon"] else Decimal("0.00")
            ),
        )

    return {
        "attempt": attempt,
        "reused": False,
    }


def create_prepaid_order(attempt, payment_id):
    """
    Creates one ecommerce Order for one captured PaymentAttempt.
    Safe to call repeatedly for the same successful payment.
    """

    with transaction.atomic():

        locked_attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)

        if locked_attempt.order_id:
            return locked_attempt.order, False

        if locked_attempt.status != "captured":
            raise ValidationError("Payment has not been captured.")

        session = CheckoutSession.objects.select_for_update().get(
            pk=locked_attempt.checkout_session_id
        )

        if session.status == CheckoutSession.Status.COMPLETED:
            raise ValidationError("This checkout session has already been completed.")

        checkout_items = list(
            session.items.select_related(
                "variant",
                "variant__product",
            ).order_by("pk")
        )

        if not checkout_items:
            raise ValidationError("The checkout session is empty.")

        variant_ids = sorted({item.variant_id for item in checkout_items})

        variants = {
            variant.pk: variant
            for variant in ProductVariant.objects.select_for_update()
            .filter(pk__in=variant_ids)
            .select_related("product")
            .order_by("pk")
        }

        prepared_items = []

        for item in checkout_items:
            variant = variants.get(item.variant_id)

            if (
                variant is None
                or not variant.is_available
                or not variant.product.is_active
            ):
                raise ValidationError(
                    f"{item.variant.product.title} is no longer available. "
                    "Payment needs to be reviewed."
                )

            if item.quantity > variant.stock:
                raise ValidationError(
                    f"Insufficient stock for {variant.product.title}. "
                    "Payment needs to be reviewed."
                )

            if variant.price != item.unit_price or variant.mrp != item.mrp:
                raise ValidationError(
                    "Product pricing changed after payment initiation. "
                    "Payment needs to be reviewed."
                )

            product = variant.product

            media = next(
                (
                    image
                    for image in product.images.all()
                    if image.is_available and image.is_main and image.file
                ),
                None,
            )

            if media is None:
                media = next(
                    (
                        image
                        for image in product.images.all()
                        if image.is_available and image.file
                    ),
                    None,
                )

            image_url = ""

            if media:
                image_url = urljoin(
                    settings.SITE_URL.rstrip("/") + "/",
                    media.file.url.lstrip("/"),
                )

            label = " : ".join(
                str(value) for value in [variant.type, variant.value] if value
            )

            prepared_items.append(
                {
                    "variant": variant,
                    "product_title": product.title,
                    "variant_label": label,
                    "product_image": image_url,
                    "unit_price": item.unit_price,
                    "mrp": item.mrp,
                    "quantity": item.quantity,
                    "line_total": item.unit_price * item.quantity,
                }
            )

        # Verify that the recorded Razorpay amount matches the stored quote.
        expected_total = (
            locked_attempt.subtotal
            - locked_attempt.coupon_discount
            + locked_attempt.shipping_fee
        )

        if amount_to_paise(expected_total) != locked_attempt.amount_paise:
            raise ValidationError("Payment amount does not match the checkout amount.")

        # Restore the coupon relation if the coupon still exists.
        coupon = None

        if locked_attempt.coupon_id:
            coupon = (
                Coupon.objects.select_for_update()
                .filter(pk=locked_attempt.coupon_id)
                .first()
            )

        snapshot = locked_attempt.address_snapshot

        order = Order.objects.create(
            user=locked_attempt.user,
            full_name=snapshot["full_name"],
            phone=snapshot["phone"],
            address_line1=snapshot["address_line1"],
            address_line2=snapshot.get("address_line2", ""),
            landmark=snapshot.get("landmark", ""),
            city=snapshot["city"],
            state=snapshot["state"],
            postal_code=snapshot["postal_code"],
            country=snapshot.get("country", "India"),
            subtotal=locked_attempt.subtotal,
            shipping_fee=locked_attempt.shipping_fee,
            total=expected_total,
            coupon=coupon,
            coupon_code=locked_attempt.coupon_code,
            coupon_name=locked_attempt.coupon_name,
            discount_type=locked_attempt.discount_type,
            discount_value=locked_attempt.discount_value,
            coupon_discount=locked_attempt.coupon_discount,
            payment_method=Order.PaymentMethod.PREPAID,
            payment_status=Order.PaymentStatus.PAID,
        )
        transaction.on_commit(
            lambda order_id=order.pk: send_order_notification_email(order_id)
        )

        if coupon:
            CouponUsage.objects.create(
                coupon=coupon,
                user=locked_attempt.user,
                order=order,
                discount_amount=locked_attempt.coupon_discount,
            )

        for item_data in prepared_items:
            variant = item_data["variant"]

            OrderItem.objects.create(
                order=order,
                status=OrderItem.Status.PLACED,
                **item_data,
            )

            variant.stock -= item_data["quantity"]
            variant.save(update_fields=["stock"])

        cart_item_ids = [
            item.cart_item_id
            for item in checkout_items
            if item.cart_item_id is not None
        ]

        if cart_item_ids:
            CartItem.objects.filter(
                pk__in=cart_item_ids,
                cart__user=locked_attempt.user,
            ).delete()

        session.status = CheckoutSession.Status.COMPLETED
        session.save(update_fields=["status", "updated_at"])

        locked_attempt.order = order
        locked_attempt.razorpay_payment_id = payment_id
        locked_attempt.paid_at = timezone.now()
        locked_attempt.save(
            update_fields=[
                "order",
                "razorpay_payment_id",
                "paid_at",
                "updated_at",
            ]
        )

        return order, True


def verify_razorpay_payment(
    *,
    razorpay_order_id,
    razorpay_payment_id,
    razorpay_signature,
    user=None,
):
    client = get_razorpay_client()

    attempt = PaymentAttempt.objects.filter(
        razorpay_order_id=razorpay_order_id,
    ).first()

    if not attempt:
        raise ValidationError("Payment attempt not found.")

    if user is not None and attempt.user_id != user.pk:
        raise ValidationError("This payment does not belong to your account.")

    if attempt.order_id:
        if attempt.razorpay_payment_id != razorpay_payment_id:
            raise ValidationError("This order is associated with a different payment.")

        return attempt.order, False

    try:
        client.utility.verify_payment_signature(
            {
                "razorpay_order_id": razorpay_order_id,
                "razorpay_payment_id": razorpay_payment_id,
                "razorpay_signature": razorpay_signature,
            }
        )
    except razorpay.errors.SignatureVerificationError:
        raise ValidationError("Invalid payment signature.")

    payment = client.payment.fetch(razorpay_payment_id)

    if payment.get("order_id") != razorpay_order_id:
        raise ValidationError("Payment does not belong to this Razorpay order.")

    if int(payment.get("amount", 0)) != attempt.amount_paise:
        raise ValidationError("Payment amount mismatch.")

    if payment.get("currency") != attempt.currency:
        raise ValidationError("Payment currency mismatch.")

    # Capture an authorized payment if automatic capture is not enabled.
    if payment.get("status") == "authorized":
        client.payment.capture(
            razorpay_payment_id,
            attempt.amount_paise,
        )

        payment = client.payment.fetch(razorpay_payment_id)

    if payment.get("status") != "captured":
        raise ValidationError(
            "Payment has not been captured. Please contact support "
            "if money has been deducted."
        )

    with transaction.atomic():
        locked_attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt.pk)

        if locked_attempt.order_id:
            return locked_attempt.order, False

        locked_attempt.status = "captured"
        locked_attempt.razorpay_payment_id = razorpay_payment_id
        locked_attempt.razorpay_signature = razorpay_signature
        locked_attempt.save(
            update_fields=[
                "status",
                "razorpay_payment_id",
                "razorpay_signature",
                "updated_at",
            ]
        )

    return create_prepaid_order(
        locked_attempt,
        razorpay_payment_id,
    )


def verify_razorpay_webhook_signature(body, signature):
    secret = settings.RAZORPAY_WEBHOOK_SECRET

    if not secret or not signature:
        return False

    expected = hmac.new(
        secret.encode("utf-8"),
        body,
        hashlib.sha256,
    ).hexdigest()

    return hmac.compare_digest(expected, signature)
