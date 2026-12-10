import json
import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt

from rest_framework import status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from administration.models import Coupon, CouponUsage
from administration.utils import calculate_coupon_discount
from catalog.models import ProductVariant

from .emails import send_order_notification_email
from .invoice import generate_invoice_pdf
from .models import (
    Address,
    Cart,
    CartItem,
    CheckoutItem,
    CheckoutSession,
    Order,
    OrderItem,
    PaymentAttempt,
    ProductReview,
    Wishlist,
    WishlistItem,
)
from .payment_services import (
    create_prepaid_order,
    create_razorpay_order,
    verify_razorpay_payment,
    verify_razorpay_webhook_signature,
)
from .serializers import (
    AddressSerializer,
    CartAddSerializer,
    CartItemSerializer,
    CartQuantitySerializer,
    CartSerializer,
    CheckoutSessionSerializer,
    ContactMessageCreateSerializer,
    OrderSerializer,
    ProductReviewSerializer,
    ReturnRequestSerializer,
    SubmitReviewSerializer,
    WishlistAddSerializer,
    WishlistItemSerializer,
    WishlistSerializer,
)

logger = logging.getLogger(__name__)


def api_result(success, message, data=None, status_code=200):
    return Response(
        {
            "success": success,
            "message": message,
            "data": data,
        },
        status=status_code,
    )


class MyOrdersPagination(PageNumberPagination):
    page_size = 16
    page_size_query_param = "page_size"
    max_page_size = 50


class CartView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        cart, _ = Cart.objects.get_or_create(user=request.user)

        cart = Cart.objects.prefetch_related(
            "items__variant__product__images",
        ).get(pk=cart.pk)

        return Response(
            {
                "success": True,
                "message": "Cart retrieved successfully.",
                "data": CartSerializer(
                    cart,
                    context={"request": request},
                ).data,
            }
        )

    def post(self, request):
        serializer = CartAddSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        variant = serializer.context["variant"]
        quantity = serializer.validated_data["quantity"]

        with transaction.atomic():
            cart, _ = Cart.objects.get_or_create(user=request.user)

            # Lock the cart while updating its items.
            cart = Cart.objects.select_for_update().get(pk=cart.pk)

            item = CartItem.objects.filter(
                cart=cart,
                variant=variant,
            ).first()

            new_quantity = quantity + (item.quantity if item else 0)

            if new_quantity > variant.stock:
                return Response(
                    {
                        "success": False,
                        "message": (f"Only {variant.stock} items are in stock."),
                        "data": None,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if item:
                item.quantity = new_quantity
                item.save(update_fields=["quantity", "updated_at"])
            else:
                item = CartItem.objects.create(
                    cart=cart,
                    variant=variant,
                    quantity=quantity,
                )

        item = CartItem.objects.select_related(
            "variant",
            "variant__product",
        ).get(pk=item.pk)

        return Response(
            {
                "success": True,
                "message": "Cart updated successfully.",
                "data": CartItemSerializer(
                    item,
                    context={"request": request},
                ).data,
            },
            status=status.HTTP_200_OK,
        )


class CartItemDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, item_id):
        serializer = CartQuantitySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        quantity = serializer.validated_data["quantity"]

        item = get_object_or_404(
            CartItem.objects.select_related(
                "cart",
                "variant",
                "variant__product",
            ),
            pk=item_id,
            cart__user=request.user,
        )

        variant = item.variant

        if not variant.is_available or not variant.product.is_active:
            return Response(
                {
                    "success": False,
                    "message": "This product variant is unavailable.",
                    "data": None,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if quantity > variant.stock:
            return Response(
                {
                    "success": False,
                    "message": (f"Only {variant.stock} items are in stock."),
                    "data": None,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        item.quantity = quantity
        item.save(update_fields=["quantity", "updated_at"])

        return Response(
            {
                "success": True,
                "message": "Cart quantity updated.",
                "data": CartItemSerializer(
                    item,
                    context={"request": request},
                ).data,
            }
        )

    def delete(self, request, item_id):
        item = get_object_or_404(
            CartItem,
            pk=item_id,
            cart__user=request.user,
        )
        item.delete()

        return Response(
            {
                "success": True,
                "message": "Item removed from cart",
                "data": None,
            }
        )


class WishlistView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        wishlist, _ = Wishlist.objects.get_or_create(user=request.user)

        wishlist = Wishlist.objects.prefetch_related(
            "items__variant__product__images",
            "items__variant__product__category",
        ).get(pk=wishlist.pk)

        return Response(
            {
                "success": True,
                "message": "Wishlist retrieved successfully.",
                "data": WishlistSerializer(
                    wishlist,
                    context={"request": request},
                ).data,
            }
        )

    def post(self, request):
        serializer = WishlistAddSerializer(
            data=request.data,
            context={"request": request},
        )

        if not serializer.is_valid():
            return api_result(
                False,
                "Invalid wishlist item.",
                serializer.errors,
                status.HTTP_400_BAD_REQUEST,
            )

        variant = serializer.context["variant"]

        wishlist, _ = Wishlist.objects.get_or_create(user=request.user)

        wishlist_item, created = WishlistItem.objects.get_or_create(
            wishlist=wishlist,
            variant=variant,
        )

        return api_result(
            True,
            "Added to wishlist" if created else "Already in wishlist",
            WishlistItemSerializer(
                wishlist_item,
                context={"request": request},
            ).data,
            status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class WishlistItemDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, item_id):
        item = get_object_or_404(
            WishlistItem,
            pk=item_id,
            wishlist__user=request.user,
        )
        item.delete()

        return Response(
            {
                "success": True,
                "message": "Product removed from wishlist",
                "data": None,
            }
        )


class AddressListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        addresses = Address.objects.filter(user=request.user)
        data = AddressSerializer(addresses, many=True).data
        return api_result(True, "Addresses retrieved.", data)

    def post(self, request):
        serializer = AddressSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        address = serializer.save()
        return api_result(
            True,
            "Address saved.",
            AddressSerializer(address).data,
            status.HTTP_201_CREATED,
        )


class AddressDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, address_id):
        address = get_object_or_404(
            Address,
            pk=address_id,
            user=request.user,
        )
        serializer = AddressSerializer(
            address,
            data=request.data,
            partial=True,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        address = serializer.save()
        return api_result(
            True,
            "Address updated.",
            AddressSerializer(address).data,
        )

    def delete(self, request, address_id):
        address = get_object_or_404(
            Address,
            pk=address_id,
            user=request.user,
        )
        was_default = address.is_default
        address.delete()

        if was_default:
            replacement = Address.objects.filter(
                user=request.user,
            ).first()
            if replacement:
                replacement.is_default = True
                replacement.save(update_fields=["is_default"])

        return api_result(True, "Address deleted.")

    def post(self, request, address_id):
        # This action sets the address as the user's default.
        address = get_object_or_404(
            Address,
            pk=address_id,
            user=request.user,
        )
        Address.objects.filter(
            user=request.user,
            is_default=True,
        ).exclude(
            pk=address.pk
        ).update(is_default=False)

        address.is_default = True
        address.save(update_fields=["is_default", "updated_at"])

        return api_result(
            True,
            "Default address updated.",
            AddressSerializer(address).data,
        )


class CheckoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):

        session_id = request.data.get("session_id")
        address_id = request.data.get("address_id")
        payment_method = request.data.get("payment_method", "cod")

        if not session_id or not address_id:
            return api_result(
                False,
                "Checkout session and delivery address are required.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        if payment_method != "cod":
            return api_result(
                False,
                "Only Cash on Delivery is currently supported.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        address = get_object_or_404(
            Address,
            pk=address_id,
            user=request.user,
        )

        try:
            with transaction.atomic():

                session = get_object_or_404(
                    CheckoutSession.objects.select_for_update(),
                    pk=session_id,
                    user=request.user,
                )

                if session.status != CheckoutSession.Status.PENDING:
                    return api_result(
                        False,
                        "This checkout session has already been processed.",
                        status_code=status.HTTP_400_BAD_REQUEST,
                    )

                if session.is_expired:
                    session.status = CheckoutSession.Status.EXPIRED
                    session.save(update_fields=["status", "updated_at"])

                    return api_result(
                        False,
                        "Your checkout session has expired. Please checkout again.",
                        status_code=status.HTTP_400_BAD_REQUEST,
                    )

                checkout_items = list(
                    session.items.select_related(
                        "variant",
                        "variant__product",
                    ).order_by("pk")
                )

                if not checkout_items:
                    return api_result(
                        False,
                        "Your checkout session is empty.",
                        status_code=status.HTTP_400_BAD_REQUEST,
                    )

                variant_ids = sorted({item.variant_id for item in checkout_items})

                locked_variants = {
                    variant.pk: variant
                    for variant in ProductVariant.objects.select_for_update()
                    .filter(pk__in=variant_ids)
                    .select_related("product")
                    .order_by("pk")
                }

                subtotal = Decimal("0.00")
                prepared_items = []

                for checkout_item in checkout_items:

                    variant = locked_variants.get(checkout_item.variant_id)

                    if (
                        variant is None
                        or not variant.is_available
                        or not variant.product.is_active
                    ):
                        return api_result(
                            False,
                            f"{checkout_item.variant.product.title} is unavailable.",
                            status_code=status.HTTP_400_BAD_REQUEST,
                        )

                    if checkout_item.quantity > variant.stock:
                        return api_result(
                            False,
                            f"Only {variant.stock} units are available for "
                            f"{variant.product.title}.",
                            status_code=status.HTTP_400_BAD_REQUEST,
                        )

                    # Do not silently charge a different price.
                    if (
                        variant.price != checkout_item.unit_price
                        or variant.mrp != checkout_item.mrp
                    ):
                        return api_result(
                            False,
                            f"The price of {variant.product.title} has changed. "
                            "Please restart checkout.",
                            status_code=status.HTTP_409_CONFLICT,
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
                        image_url = request.build_absolute_uri(media.file.url)

                    label = " : ".join(
                        str(value)
                        for value in [
                            variant.type,
                            variant.value,
                        ]
                        if value
                    )

                    line_total = checkout_item.unit_price * checkout_item.quantity

                    subtotal += line_total

                    prepared_items.append(
                        {
                            "variant": variant,
                            "product_title": product.title,
                            "variant_label": label,
                            "product_image": image_url,
                            "unit_price": checkout_item.unit_price,
                            "mrp": checkout_item.mrp,
                            "quantity": checkout_item.quantity,
                            "line_total": line_total,
                        }
                    )

                # Coupon calculation
                coupon_code = request.data.get("coupon_code")
                coupon = None
                coupon_discount = Decimal("0.00")

                if coupon_code:

                    coupon = get_object_or_404(
                        Coupon,
                        code=coupon_code.strip().upper(),
                    )

                    coupon_discount = calculate_coupon_discount(
                        coupon=coupon,
                        user=request.user,
                        subtotal=subtotal,
                    )

                # Delivery charge calculation
                discounted_subtotal = subtotal - coupon_discount

                if discounted_subtotal > Decimal("999.00"):
                    shipping_fee = Decimal("0.00")
                else:
                    shipping_fee = Decimal("100.00")

                # Final order total
                total = discounted_subtotal + shipping_fee

                order = Order.objects.create(
                    user=request.user,
                    full_name=address.full_name,
                    phone=address.phone,
                    address_line1=address.address_line1,
                    address_line2=address.address_line2,
                    landmark=address.landmark,
                    city=address.city,
                    state=address.state,
                    postal_code=address.postal_code,
                    country=address.country,
                    subtotal=subtotal,
                    shipping_fee=shipping_fee,
                    total=total,
                    coupon=coupon,
                    coupon_code=coupon.code if coupon else "",
                    coupon_name=coupon.name if coupon else "",
                    discount_type=coupon.discount_type if coupon else "",
                    discount_value=coupon.discount_value if coupon else Decimal("0.00"),
                    coupon_discount=coupon_discount,
                    payment_method=Order.PaymentMethod.COD,
                    payment_status=Order.PaymentStatus.PENDING,
                )

                transaction.on_commit(
                    lambda order_id=order.pk: send_order_notification_email(order_id)
                )

                if coupon:
                    CouponUsage.objects.create(
                        coupon=coupon,
                        user=request.user,
                        order=order,
                        discount_amount=coupon_discount,
                    )

                for item_data in prepared_items:

                    variant = item_data["variant"]

                    OrderItem.objects.create(
                        order=order,
                        **item_data,
                    )

                    variant.stock -= item_data["quantity"]

                    variant.save(update_fields=["stock"])

                # Remove only the cart rows attached to this session.
                cart_item_ids = [
                    item.cart_item_id
                    for item in checkout_items
                    if item.cart_item_id is not None
                ]

                if cart_item_ids:
                    CartItem.objects.filter(
                        pk__in=cart_item_ids,
                        cart__user=request.user,
                    ).delete()

                session.status = CheckoutSession.Status.COMPLETED

                session.save(update_fields=["status", "updated_at"])

            order = Order.objects.prefetch_related("items").get(pk=order.pk)

            return api_result(
                True,
                "Order placed successfully.",
                OrderSerializer(
                    order,
                    context={"request": request},
                ).data,
                status.HTTP_201_CREATED,
            )

        except CheckoutSession.DoesNotExist:
            return api_result(
                False,
                "Checkout session not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )


class CheckoutSessionView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        mode = request.data.get("mode")

        if mode not in CheckoutSession.Mode.values:
            return api_result(
                False,
                "Invalid checkout mode.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():

            items_to_create = []

            if mode == CheckoutSession.Mode.CART:

                cart = Cart.objects.filter(
                    user=request.user,
                ).first()

                if not cart:
                    return api_result(
                        False,
                        "Your cart is empty.",
                        status_code=status.HTTP_400_BAD_REQUEST,
                    )

                cart_items = list(
                    cart.items.select_for_update()
                    .select_related("variant")
                    .order_by("pk")
                )

                if not cart_items:
                    return api_result(
                        False,
                        "Your cart is empty.",
                        status_code=status.HTTP_400_BAD_REQUEST,
                    )

                variant_ids = sorted({item.variant_id for item in cart_items})

                variants = {
                    variant.pk: variant
                    for variant in ProductVariant.objects.select_for_update()
                    .filter(pk__in=variant_ids)
                    .select_related("product")
                    .order_by("pk")
                }

                for item in cart_items:

                    variant = variants.get(item.variant_id)

                    if (
                        variant is None
                        or not variant.is_available
                        or not variant.product.is_active
                    ):
                        return api_result(
                            False,
                            "One or more cart products are unavailable.",
                            status_code=status.HTTP_400_BAD_REQUEST,
                        )

                    if item.quantity > variant.stock:
                        return api_result(
                            False,
                            f"Only {variant.stock} items are available "
                            f"for {variant.product.title}.",
                            status_code=status.HTTP_400_BAD_REQUEST,
                        )

                    items_to_create.append(
                        {
                            "variant": variant,
                            "cart_item": item,
                            "quantity": item.quantity,
                            "unit_price": variant.price,
                            "mrp": variant.mrp,
                        }
                    )

            else:

                try:
                    variant_id = int(request.data.get("variant_id"))
                    quantity = int(request.data.get("quantity", 1))

                    if variant_id < 1 or quantity < 1:
                        raise ValueError

                except (TypeError, ValueError):
                    return api_result(
                        False,
                        "Valid variant and quantity are required.",
                        status_code=status.HTTP_400_BAD_REQUEST,
                    )

                variant = get_object_or_404(
                    ProductVariant.objects.select_for_update().select_related(
                        "product"
                    ),
                    pk=variant_id,
                )

                if not variant.is_available or not variant.product.is_active:
                    return api_result(
                        False,
                        "This product variant is unavailable.",
                        status_code=status.HTTP_400_BAD_REQUEST,
                    )

                if quantity > variant.stock:
                    return api_result(
                        False,
                        f"Only {variant.stock} items are available.",
                        status_code=status.HTTP_400_BAD_REQUEST,
                    )

                items_to_create.append(
                    {
                        "variant": variant,
                        "cart_item": None,
                        "quantity": quantity,
                        "unit_price": variant.price,
                        "mrp": variant.mrp,
                    }
                )

            # All validations succeeded.
            session = CheckoutSession.objects.create(
                user=request.user,
                mode=mode,
            )

            CheckoutItem.objects.bulk_create(
                [
                    CheckoutItem(
                        session=session,
                        **item_data,
                    )
                    for item_data in items_to_create
                ]
            )

        session = CheckoutSession.objects.prefetch_related(
            "items__variant__product__images",
        ).get(pk=session.pk)

        return api_result(
            True,
            "Checkout session created successfully.",
            CheckoutSessionSerializer(
                session,
                context={"request": request},
            ).data,
            status.HTTP_201_CREATED,
        )

    def get(self, request):
        session_id = request.query_params.get("session_id")

        if not session_id:
            return api_result(
                False,
                "Checkout session ID is required.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        session = get_object_or_404(
            CheckoutSession.objects.prefetch_related(
                "items__variant__product__images",
            ),
            pk=session_id,
            user=request.user,
        )

        if session.status != CheckoutSession.Status.PENDING:
            return api_result(
                False,
                "This checkout session is no longer available.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        if session.is_expired:
            session.status = CheckoutSession.Status.EXPIRED
            session.save(update_fields=["status", "updated_at"])

            return api_result(
                False,
                "Your checkout session has expired. Please start again.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        return api_result(
            True,
            "Checkout session retrieved successfully.",
            CheckoutSessionSerializer(
                session,
                context={"request": request},
            ).data,
        )


class CreateRazorpayOrderView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        session_id = request.data.get("session_id")
        address_id = request.data.get("address_id")
        coupon_code = request.data.get("coupon_code", "").strip().upper()

        if not session_id or not address_id:
            return api_result(
                False,
                "Checkout session and delivery address are required.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        try:
            result = create_razorpay_order(
                user=request.user,
                session_id=session_id,
                address_id=address_id,
                coupon_code=coupon_code,
            )

            attempt = result["attempt"]

            return api_result(
                True,
                "Payment order created successfully.",
                {
                    "attempt_id": attempt.pk,
                    "razorpay_key_id": settings.RAZORPAY_KEY_ID,
                    "razorpay_order_id": attempt.razorpay_order_id,
                    "amount": attempt.amount_paise,
                    "currency": attempt.currency,
                    "subtotal": attempt.subtotal,
                    "shipping_fee": attempt.shipping_fee,
                    "coupon_discount": attempt.coupon_discount,
                    "total": (
                        attempt.subtotal
                        - attempt.coupon_discount
                        + attempt.shipping_fee
                    ),
                    "reused": result["reused"],
                },
                status.HTTP_200_OK if result["reused"] else status.HTTP_201_CREATED,
            )

        except CheckoutSession.DoesNotExist:
            return api_result(
                False,
                "Checkout session not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        except Address.DoesNotExist:
            return api_result(
                False,
                "Delivery address not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        except DRFValidationError as exc:
            return api_result(
                False,
                str(exc.detail),
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        except Exception:
            logger.exception("Razorpay order creation failed.")

            return api_result(
                False,
                "Unable to initiate payment. Please try again.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class VerifyRazorpayPaymentView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        razorpay_order_id = request.data.get("razorpay_order_id")
        razorpay_payment_id = request.data.get("razorpay_payment_id")
        razorpay_signature = request.data.get("razorpay_signature")

        if not all(
            [
                razorpay_order_id,
                razorpay_payment_id,
                razorpay_signature,
            ]
        ):
            return api_result(
                False,
                "Payment verification details are incomplete.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        try:
            order, created = verify_razorpay_payment(
                razorpay_order_id=razorpay_order_id,
                razorpay_payment_id=razorpay_payment_id,
                razorpay_signature=razorpay_signature,
                user=request.user,
            )

            order = Order.objects.prefetch_related("items").get(
                pk=order.pk,
                user=request.user,
            )

            return api_result(
                True,
                (
                    "Payment verified and order placed successfully."
                    if created
                    else "Payment and order already verified."
                ),
                OrderSerializer(
                    order,
                    context={"request": request},
                ).data,
                status.HTTP_201_CREATED if created else status.HTTP_200_OK,
            )

        except DRFValidationError as exc:
            return api_result(
                False,
                str(exc.detail),
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        except Exception:
            logger.exception("Razorpay payment verification failed.")

            return api_result(
                False,
                "Payment verification could not be completed. "
                "Please check your orders before retrying.",
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


@method_decorator(csrf_exempt, name="dispatch")
class RazorpayWebhookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):

        body = request.body
        signature = request.headers.get("X-Razorpay-Signature", "")

        if not verify_razorpay_webhook_signature(body, signature):
            return Response(
                {"success": False, "message": "Invalid webhook signature."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return Response(
                {"success": False, "message": "Invalid webhook payload."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        event = payload.get("event")

        payment = payload.get("payload", {}).get("payment", {}).get("entity", {})

        if event not in ["payment.captured", "payment.failed"]:
            return Response(
                {"success": True, "message": "Event ignored."},
                status=status.HTTP_200_OK,
            )

        razorpay_order_id = payment.get("order_id")
        razorpay_payment_id = payment.get("id")

        if not razorpay_order_id or not razorpay_payment_id:
            return Response(
                {"success": False, "message": "Payment details missing."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        attempt = PaymentAttempt.objects.filter(
            razorpay_order_id=razorpay_order_id,
        ).first()

        # Ignore payments that do not belong to this application.
        if not attempt:
            logger.warning(
                "Razorpay webhook received for unknown order: %s",
                razorpay_order_id,
            )

            return Response(
                {"success": True, "message": "Unknown order ignored."},
                status=status.HTTP_200_OK,
            )

        if (
            int(payment.get("amount", 0)) != attempt.amount_paise
            or payment.get("currency") != attempt.currency
        ):
            logger.error(
                "Razorpay webhook amount/currency mismatch: %s",
                razorpay_order_id,
            )

            return Response(
                {"success": False, "message": "Payment details mismatch."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if event == "payment.failed":

            with transaction.atomic():
                locked_attempt = PaymentAttempt.objects.select_for_update().get(
                    pk=attempt.pk
                )

                # Never downgrade a captured payment.
                if locked_attempt.status != "captured" and not locked_attempt.order_id:
                    locked_attempt.status = "failed"
                    locked_attempt.razorpay_payment_id = razorpay_payment_id
                    locked_attempt.failure_reason = payment.get(
                        "error_description", "Payment failed."
                    )
                    locked_attempt.save(
                        update_fields=[
                            "status",
                            "razorpay_payment_id",
                            "failure_reason",
                            "updated_at",
                        ]
                    )

            return Response(
                {"success": True, "message": "Failed payment recorded."},
                status=status.HTTP_200_OK,
            )

        # Only a captured event can create a prepaid ecommerce order.
        if payment.get("status") != "captured":
            return Response(
                {"success": True, "message": "Payment is not captured yet."},
                status=status.HTTP_200_OK,
            )

        try:
            with transaction.atomic():
                locked_attempt = PaymentAttempt.objects.select_for_update().get(
                    pk=attempt.pk
                )

                if locked_attempt.order_id:
                    return Response(
                        {"success": True, "message": "Order already processed."},
                        status=status.HTTP_200_OK,
                    )

                locked_attempt.status = "captured"
                locked_attempt.razorpay_payment_id = razorpay_payment_id
                locked_attempt.save(
                    update_fields=[
                        "status",
                        "razorpay_payment_id",
                        "updated_at",
                    ]
                )

            create_prepaid_order(
                locked_attempt,
                razorpay_payment_id,
            )

        except Exception:
            logger.exception(
                "Captured Razorpay payment needs order finalization: %s",
                razorpay_order_id,
            )

            PaymentAttempt.objects.filter(
                pk=attempt.pk,
                order__isnull=True,
            ).update(
                failure_reason=(
                    "Payment captured, but order finalization requires review. "
                    "Check server logs and reconcile this payment."
                )
            )

            # The payment is already captured. Return 200 to avoid endless
            # webhook retries; this exception must be investigated by the team.

        return Response(
            {"success": True, "message": "Webhook processed."},
            status=status.HTTP_200_OK,
        )


class MyOrdersView(APIView):
    permission_classes = [IsAuthenticated]
    pagination_class = MyOrdersPagination

    def get(self, request):
        orders = (
            Order.objects.filter(user=request.user)
            .prefetch_related("items")
            .order_by("-created_at")
        )

        # Status filter
        selected_status = request.query_params.get("status", "all")

        if selected_status != "all":
            valid_statuses = OrderItem.Status.values

            if selected_status not in valid_statuses:
                return api_result(
                    False,
                    "Invalid order status.",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            orders = orders.filter(items__status=selected_status).distinct()

        # Date filter
        selected_date = request.query_params.get("date", "all")

        valid_date_filters = [
            "all",
            "day",
            "week",
            "month",
            "year",
        ]

        if selected_date not in valid_date_filters:
            return api_result(
                False,
                "Invalid date filter.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        if selected_date != "all":
            now = timezone.localtime(timezone.now())

            start = now.replace(
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            )

            if selected_date == "week":
                start -= timedelta(days=start.weekday())

            elif selected_date == "month":
                start = start.replace(day=1)

            elif selected_date == "year":
                start = start.replace(month=1, day=1)

            orders = orders.filter(
                created_at__gte=start,
                created_at__lte=now,
            )

        # Pagination (after applying filters)
        paginator = self.pagination_class()
        paginated_orders = paginator.paginate_queryset(
            orders,
            request,
            view=self,
        )

        serializer = OrderSerializer(
            paginated_orders,
            many=True,
            context={"request": request},
        )

        return api_result(
            True,
            "Orders retrieved successfully.",
            {
                "count": paginator.page.paginator.count,
                "page_size": paginator.get_page_size(request),
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": serializer.data,
            },
        )


class MyOrderDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, order_number):
        order = get_object_or_404(
            Order.objects.prefetch_related("items"),
            order_number=order_number,
            user=request.user,
        )
        return api_result(
            True,
            "Order retrieved successfully.",
            OrderSerializer(
                order,
                context={"request": request},
            ).data,
        )


class DownloadInvoiceView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, order_number):
        order = get_object_or_404(
            Order.objects.prefetch_related("items"),
            order_number=order_number,
            user=request.user,
        )

        # Prevent invoice download for cancelled orders
        if (
            order.items.exists()
            and not order.items.exclude(status=OrderItem.Status.CANCELLED).exists()
        ):
            return Response(
                {
                    "success": False,
                    "message": "Invoice is not available for cancelled orders.",
                    "data": None,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        pdf_buffer = generate_invoice_pdf(order)
        filename = f"Invoice-{order.order_number}.pdf"

        response = FileResponse(
            pdf_buffer,
            content_type="application/pdf",
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'

        return response


class CancelOrderItemView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_number, item_id):
        with transaction.atomic():
            order = get_object_or_404(
                Order.objects.select_for_update(),
                order_number=order_number,
                user=request.user,
            )

            item = get_object_or_404(
                OrderItem.objects.select_for_update(),
                pk=item_id,
                order=order,
            )

            refund_upi_id = request.data.get("refund_upi_id", "")

            if not isinstance(refund_upi_id, str):
                return api_result(
                    False,
                    "Invalid UPI ID.",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            refund_upi_id = refund_upi_id.strip()

            if order.payment_method == Order.PaymentMethod.PREPAID and not refund_upi_id:
                return api_result(
                    False,
                    "UPI ID is required for prepaid order cancellation.",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            # Only placed products can be cancelled.
            if item.status != OrderItem.Status.PLACED:
                return api_result(
                    False,
                    "Only placed products can be cancelled.",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            # Restore stock for the cancelled product.
            if item.variant_id:
                ProductVariant.objects.filter(pk=item.variant_id).update(
                    stock=F("stock") + item.quantity
                )

            # Update product cancellation status.
            item.status = OrderItem.Status.CANCELLED
            item.cancelled_at = timezone.now()
            item.refund_upi_id = refund_upi_id

            item.save(
                update_fields=[
                    "status",
                    "cancelled_at",
                    "refund_upi_id",
                ]
            )

            # Get all products that have not been cancelled.
            remaining_items = order.items.exclude(status=OrderItem.Status.CANCELLED)

            # Recalculate subtotal.
            new_subtotal = sum(
                (product.line_total for product in remaining_items),
                Decimal("0.00"),
            )

            # Recalculate shipping fee.
            if not remaining_items.exists():
                # All products are cancelled.
                new_shipping_fee = Decimal("0.00")

            elif new_subtotal > Decimal("999.00"):
                new_shipping_fee = Decimal("0.00")

            else:
                new_shipping_fee = Decimal("100.00")

            # Remove the entire coupon discount.
            order.subtotal = new_subtotal
            order.shipping_fee = new_shipping_fee
            order.coupon_discount = Decimal("0.00")

            # Recalculate final order total.
            order.total = new_subtotal + new_shipping_fee

            order.save(
                update_fields=[
                    "subtotal",
                    "shipping_fee",
                    "coupon_discount",
                    "total",
                ]
            )

        # Fetch updated order details.
        order = Order.objects.prefetch_related("items").get(pk=order.pk)

        return api_result(
            True,
            "Product cancelled successfully.",
            OrderSerializer(
                order,
                context={"request": request},
            ).data,
        )


class ReturnOrderItemView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_number, item_id):
        serializer = ReturnRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            order = get_object_or_404(
                Order.objects.select_for_update(),
                order_number=order_number,
                user=request.user,
            )

            item = get_object_or_404(
                OrderItem.objects.select_for_update(),
                pk=item_id,
                order=order,
            )

            if item.status != OrderItem.Status.DELIVERED:
                return api_result(
                    False,
                    "Only delivered products can be returned.",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            if not item.delivered_at:
                return api_result(
                    False,
                    "Delivery date is unavailable. Please contact support.",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            deadline = item.delivered_at + timedelta(hours=24)

            if timezone.now() > deadline:
                return api_result(
                    False,
                    "The 24-hour return window has expired.",
                    status_code=status.HTTP_400_BAD_REQUEST,
                )

            item.status = OrderItem.Status.RETURN_REQUESTED
            item.return_status = OrderItem.ReturnStatus.PENDING
            item.return_requested_at = timezone.now()
            item.return_reason = serializer.validated_data["reason"]
            item.refund_upi_id = serializer.validated_data["refund_upi_id"]

            proof = serializer.validated_data.get("proof")

            if proof:
                item.return_reason_proof = proof

            item.save(
                update_fields=[
                    "status",
                    "return_status",
                    "return_requested_at",
                    "return_reason",
                    "return_reason_proof",
                    "refund_upi_id",
                ]
            )

        order = Order.objects.prefetch_related("items").get(pk=order.pk)

        return api_result(
            True,
            "Return request submitted successfully.",
            OrderSerializer(
                order,
                context={"request": request},
            ).data,
            status.HTTP_200_OK,
        )


class OrderItemReviewView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_number, item_id):
        serializer = SubmitReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        order = get_object_or_404(
            Order,
            order_number=order_number,
            user=request.user,
        )

        item = get_object_or_404(
            OrderItem.objects.select_related("variant__product"),
            pk=item_id,
            order=order,
        )

        if item.status not in [
            OrderItem.Status.DELIVERED,
            OrderItem.Status.RETURN_REQUESTED,
            OrderItem.Status.RETURNED,
        ]:
            return api_result(
                False,
                "You can review a product after delivery.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        if not item.variant_id:
            return api_result(
                False,
                "The original product is unavailable for review.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        product = item.variant.product

        if ProductReview.objects.filter(
            product=product,
            user=request.user,
        ).exists():
            return api_result(
                False,
                "You have already reviewed this product. "
                "You can edit your existing review from My Reviews.",
                None,
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        review = ProductReview.objects.create(
            product=product,
            user=request.user,
            rating=serializer.validated_data["rating"],
            review=serializer.validated_data["review"],
        )

        return api_result(
            True,
            "Product review submitted successfully.",
            ProductReviewSerializer(
                review,
                context={"request": request},
            ).data,
            status.HTTP_201_CREATED,
        )


class ApplyCouponView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        session_id = request.data.get("session_id")
        code = request.data.get("code", "").strip().upper()

        if not session_id:
            return api_result(
                False,
                "Checkout session ID is required.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        if not code:
            return api_result(
                False,
                "Please enter a coupon code.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        session = get_object_or_404(
            CheckoutSession.objects.prefetch_related("items"),
            pk=session_id,
            user=request.user,
        )

        if session.status != CheckoutSession.Status.PENDING:
            return api_result(
                False,
                "This checkout session is no longer available.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        if session.is_expired:
            session.status = CheckoutSession.Status.EXPIRED
            session.save(update_fields=["status", "updated_at"])

            return api_result(
                False,
                "Your checkout session has expired. Please start again.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        checkout_items = list(session.items.all())

        if not checkout_items:
            return api_result(
                False,
                "Your checkout session is empty.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        subtotal = sum(
            (item.unit_price * item.quantity for item in checkout_items),
            Decimal("0.00"),
        )

        coupon = Coupon.objects.filter(code=code).first()

        if not coupon:
            return api_result(
                False,
                "Invalid coupon code.",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        try:
            coupon_discount = calculate_coupon_discount(
                coupon=coupon,
                user=request.user,
                subtotal=subtotal,
            )
        except ValidationError as exc:
            return api_result(
                False,
                (exc.messages[0] if hasattr(exc, "messages") else str(exc)),
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        discounted_subtotal = subtotal - coupon_discount

        # Same delivery rule as CheckoutView.
        if discounted_subtotal > Decimal("999.00"):
            shipping_fee = Decimal("0.00")
        else:
            shipping_fee = Decimal("100.00")

        total = discounted_subtotal + shipping_fee

        return api_result(
            True,
            "Coupon applied successfully.",
            {
                "code": coupon.code,
                "name": coupon.name,
                "discount_type": coupon.discount_type,
                "discount_value": coupon.discount_value,
                "subtotal": subtotal,
                "discount_amount": coupon_discount,
                "shipping_fee": shipping_fee,
                "total": total,
            },
        )


class ContactCreateView(APIView):

    permission_classes = [AllowAny]

    def post(self, request):

        serializer = ContactMessageCreateSerializer(data=request.data)

        if serializer.is_valid():
            user = request.user if request.user.is_authenticated else None

            serializer.save(user=user)

            return Response(
                {
                    "success": True,
                    "message": "Your message has been submitted successfully. Our team will contact you soon.",
                    "data": serializer.data,
                },
                status=status.HTTP_201_CREATED,
            )

        return Response(
            {
                "success": False,
                "message": "Please correct the submitted information.",
                "errors": serializer.errors,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )


class MyReviewsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        reviews = (
            ProductReview.objects.filter(
                user=request.user,
            )
            .select_related(
                "product",
                "product__category",
            )
            .order_by("-modified_at")
        )

        serializer = ProductReviewSerializer(
            reviews,
            many=True,
            context={"request": request},
        )

        return api_result(
            True,
            "Your reviews retrieved successfully.",
            serializer.data,
        )


class ReviewDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, review_id):
        review = get_object_or_404(
            ProductReview,
            pk=review_id,
            user=request.user,
        )

        serializer = SubmitReviewSerializer(
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)

        for field, value in serializer.validated_data.items():
            setattr(review, field, value)

        review.save()

        return api_result(
            True,
            "Your review updated successfully.",
            ProductReviewSerializer(review).data,
        )

    def delete(self, request, review_id):
        review = get_object_or_404(
            ProductReview,
            pk=review_id,
            user=request.user,
        )

        review.delete()

        return api_result(
            True,
            "Your review deleted successfully.",
        )
