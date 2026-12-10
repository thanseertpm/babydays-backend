import re
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from rest_framework import serializers

from catalog.models import Product, ProductVariant

from .models import (
    Address,
    Cart,
    CartItem,
    CheckoutItem,
    CheckoutSession,
    ContactMessage,
    Order,
    OrderItem,
    ProductReview,
    Wishlist,
    WishlistItem,
)


class CartAddSerializer(serializers.Serializer):
    variant_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, default=1)

    def validate_variant_id(self, value):
        try:
            variant = ProductVariant.objects.select_related("product").get(pk=value)
        except ProductVariant.DoesNotExist:
            raise serializers.ValidationError("Product variant not found.")

        if not variant.is_available:
            raise serializers.ValidationError("This product variant is unavailable.")

        if not variant.product.is_active:
            raise serializers.ValidationError("This product is unavailable.")

        self.context["variant"] = variant
        return value

    def validate(self, attrs):
        variant = self.context["variant"]

        if attrs["quantity"] > variant.stock:
            raise serializers.ValidationError(
                {"quantity": (f"Only {variant.stock} items are in stock.")}
            )

        return attrs


class CartQuantitySerializer(serializers.Serializer):
    quantity = serializers.IntegerField(min_value=1)


class CartItemSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(
        source="variant.product_id",
        read_only=True,
    )
    product_title = serializers.CharField(
        source="variant.product.title",
        read_only=True,
    )
    product_slug = serializers.CharField(
        source="variant.product.slug",
        read_only=True,
    )
    category_slug = serializers.CharField(
        source="variant.product.category.slug", read_only=True
    )
    main_image = serializers.SerializerMethodField()
    variant_id = serializers.IntegerField(
        source="variant.id",
        read_only=True,
    )
    variant_label = serializers.SerializerMethodField()
    price = serializers.DecimalField(
        source="variant.price",
        max_digits=10,
        decimal_places=2,
        read_only=True,
    )
    mrp = serializers.DecimalField(
        source="variant.mrp",
        max_digits=10,
        decimal_places=2,
        read_only=True,
    )
    stock = serializers.IntegerField(
        source="variant.stock",
        read_only=True,
    )

    class Meta:
        model = CartItem
        fields = [
            "id",
            "product_id",
            "product_title",
            "product_slug",
            "category_slug",
            "main_image",
            "variant_id",
            "variant_label",
            "quantity",
            "price",
            "mrp",
            "stock",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_main_image(self, obj):
        product = obj.variant.product

        media_files = product.images.all()

        media = next(
            (
                item
                for item in media_files
                if item.is_available and item.is_main and item.file
            ),
            None,
        )

        if media is None:
            media = next(
                (item for item in media_files if item.is_available and item.file),
                None,
            )

        if media is None:
            return None

        request = self.context.get("request")
        url = media.file.url

        return request.build_absolute_uri(url) if request else url

    def get_variant_label(self, obj):
        variant = obj.variant

        parts = [
            getattr(variant, "type", None),
            getattr(variant, "value", None),
        ]

        return " : ".join(str(part) for part in parts if part)


class CartSerializer(serializers.ModelSerializer):
    items = CartItemSerializer(many=True, read_only=True)
    item_count = serializers.SerializerMethodField()
    total = serializers.SerializerMethodField()

    class Meta:
        model = Cart
        fields = [
            "id",
            "items",
            "item_count",
            "total",
            "created_at",
            "updated_at",
        ]

    def get_item_count(self, obj):
        return sum(item.quantity for item in obj.items.all())

    def get_total(self, obj):
        total = sum(
            (item.variant.price * item.quantity for item in obj.items.all()),
            start=0,
        )
        return f"{total:.2f}"


class WishlistAddSerializer(serializers.Serializer):
    variant_id = serializers.IntegerField(min_value=1)

    def validate_variant_id(self, value):
        try:
            variant = ProductVariant.objects.select_related("product").get(
                id=value,
                is_available=True,
                product__is_active=True,
            )
        except ProductVariant.DoesNotExist:
            raise serializers.ValidationError("This product option is unavailable.")

        self.context["variant"] = variant
        return value


class WishlistItemSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(
        source="variant.product.id",
        read_only=True,
    )
    product_title = serializers.CharField(
        source="variant.product.title",
        read_only=True,
    )
    product_slug = serializers.CharField(
        source="variant.product.slug",
        read_only=True,
    )
    category_slug = serializers.CharField(
        source="variant.product.category.slug",
        read_only=True,
    )
    main_image = serializers.SerializerMethodField()
    variant_id = serializers.IntegerField(
        source="variant.id",
        read_only=True,
    )
    variant_label = serializers.SerializerMethodField()
    price = serializers.DecimalField(
        source="variant.price",
        max_digits=10,
        decimal_places=2,
        read_only=True,
    )
    mrp = serializers.DecimalField(
        source="variant.mrp",
        max_digits=10,
        decimal_places=2,
        read_only=True,
    )
    stock = serializers.IntegerField(
        source="variant.stock",
        read_only=True,
    )

    class Meta:
        model = WishlistItem
        fields = [
            "id",
            "product_id",
            "product_title",
            "product_slug",
            "category_slug",
            "main_image",
            "variant_id",
            "variant_label",
            "price",
            "mrp",
            "stock",
            "created_at",
        ]
        read_only_fields = fields

    def get_main_image(self, obj):
        media_files = obj.variant.product.images.all()

        media = next(
            (
                item
                for item in media_files
                if item.is_available and item.is_main and item.file
            ),
            None,
        )

        if media is None:
            media = next(
                (item for item in media_files if item.is_available and item.file),
                None,
            )

        if media is None:
            return None

        request = self.context.get("request")
        url = media.file.url

        return request.build_absolute_uri(url) if request else url

    def get_variant_label(self, obj):
        variant = obj.variant

        parts = [
            getattr(variant, "type", None),
            getattr(variant, "value", None),
        ]

        return " : ".join(str(part) for part in parts if part)


class WishlistSerializer(serializers.ModelSerializer):
    items = WishlistItemSerializer(many=True, read_only=True)

    class Meta:
        model = Wishlist
        fields = ["id", "items", "created_at", "updated_at"]


class ProductReviewSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)
    product_title = serializers.CharField(source="product.title", read_only=True)
    product_slug = serializers.CharField(source="product.slug", read_only=True)
    product_image = serializers.SerializerMethodField()

    class Meta:
        model = ProductReview
        fields = [
            "id",
            "product",
            "product_title",
            "product_slug",
            "product_image",
            "user",
            "username",
            "rating",
            "review",
            "created_at",
            "modified_at",
        ]
        read_only_fields = fields

    def get_product_image(self, obj):
        image = obj.product.images.filter(
            is_available=True,
            is_main=True,
        ).first()

        if not image:
            image = obj.product.images.filter(
                is_available=True,
            ).first()

        if not image or not image.file:
            return None

        request = self.context.get("request")
        image_url = image.file.url

        return request.build_absolute_uri(image_url) if request else image_url


class AddressSerializer(serializers.ModelSerializer):

    class Meta:
        model = Address
        exclude = ["user"]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_full_name(self, value):
        value = value.strip()

        if len(value) < 2:
            raise serializers.ValidationError(
                "Full name must contain at least 2 characters."
            )

        if not re.fullmatch(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ .'-]*", value):
            raise serializers.ValidationError(
                "Full name can contain only letters, spaces, dots, apostrophes, and hyphens."
            )

        return value

    def validate_phone(self, value):
        value = value.strip()

        # Accept 10-digit Indian mobile numbers or +91 followed by 10 digits.
        if not re.fullmatch(r"(?:\+91)?[6-9]\d{9}", value):
            raise serializers.ValidationError(
                "Enter a valid 10-digit Indian mobile number."
            )

        return value

    def validate_address_line1(self, value):
        value = value.strip()

        if len(value) < 5:
            raise serializers.ValidationError(
                "Address must contain at least 5 characters."
            )

        return value

    def validate_address_line2(self, value):
        return value.strip()

    def validate_landmark(self, value):
        return value.strip()

    def validate_city(self, value):
        value = value.strip()

        if len(value) < 2:
            raise serializers.ValidationError(
                "City must contain at least 2 characters."
            )

        if not re.fullmatch(r"[A-Za-zÀ-ÿ .'-]+", value):
            raise serializers.ValidationError("Enter a valid city name.")

        return value

    def validate_state(self, value):
        value = value.strip()

        if len(value) < 2:
            raise serializers.ValidationError(
                "State must contain at least 2 characters."
            )

        if not re.fullmatch(r"[A-Za-zÀ-ÿ .'-]+", value):
            raise serializers.ValidationError("Enter a valid state name.")

        return value

    def validate_postal_code(self, value):
        value = value.strip()

        if not re.fullmatch(r"[1-9][0-9]{5}", value):
            raise serializers.ValidationError("Enter a valid 6-digit Indian PIN code.")

        return value

    def validate_country(self, value):
        value = value.strip()

        if not value:
            raise serializers.ValidationError("Country is required.")

        return value

    def validate_address_type(self, value):
        allowed_types = ["home", "work", "other"]

        if value not in allowed_types:
            raise serializers.ValidationError(
                "Address type must be Home, Work, or Other."
            )

        return value

    def create(self, validated_data):
        request = self.context["request"]

        address = Address.objects.create(
            user=request.user,
            **validated_data,
        )

        # Make the first saved address the default.
        if (
            not Address.objects.filter(
                user=request.user,
            )
            .exclude(pk=address.pk)
            .exists()
        ):
            address.is_default = True
            address.save(update_fields=["is_default"])

        return address


class OrderItemSerializer(serializers.ModelSerializer):
    has_reviewed = serializers.SerializerMethodField()
    review_rating = serializers.SerializerMethodField()

    can_cancel = serializers.SerializerMethodField()
    can_return = serializers.SerializerMethodField()
    can_review = serializers.SerializerMethodField()
    return_deadline = serializers.SerializerMethodField()
    return_reason_proof_url = serializers.SerializerMethodField()

    class Meta:
        model = OrderItem
        fields = [
            "id",
            "product_title",
            "variant_label",
            "product_image",
            "unit_price",
            "mrp",
            "quantity",
            "line_total",
            # Item-specific lifecycle
            "status",
            "shipped_at",
            "delivered_at",
            "cancelled_at",
            # Item-specific return information
            "return_requested_at",
            "return_reason",
            "return_reason_proof_url",
            "return_status",
            "return_admin_note",
            "returned_at",
            "return_deadline",
            "refund_upi_id",
            # Available customer actions
            "can_cancel",
            "can_return",
            "can_review",
            "has_reviewed",
            "review_rating",
        ]
        read_only_fields = fields

    def get_review(self, obj):
        request = self.context.get("request")

        if not request or not request.user.is_authenticated:
            return None

        if not obj.variant_id:
            return None

        return ProductReview.objects.filter(
            user=request.user,
            product_id=obj.variant.product_id,
        ).first()

    def get_has_reviewed(self, obj):
        return self.get_review(obj) is not None

    def get_review_rating(self, obj):
        review = self.get_review(obj)
        return review.rating if review else None

    def get_can_cancel(self, obj):
        return obj.status == OrderItem.Status.PLACED

    def get_return_deadline(self, obj):
        if not obj.delivered_at:
            return None

        return obj.delivered_at + timedelta(hours=24)

    def get_can_return(self, obj):
        if obj.status != OrderItem.Status.DELIVERED:
            return False

        if not obj.delivered_at:
            return False

        deadline = obj.delivered_at + timedelta(hours=24)

        return timezone.now() <= deadline

    def get_can_review(self, obj):
        return obj.status in [
            OrderItem.Status.DELIVERED,
            OrderItem.Status.RETURN_REQUESTED,
            OrderItem.Status.RETURNED,
        ]

    def get_return_reason_proof_url(self, obj):
        if not obj.return_reason_proof:
            return None

        request = self.context.get("request")
        url = obj.return_reason_proof.url

        return request.build_absolute_uri(url) if request else url


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)

    delivery_address = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = [
            "id",
            "order_number",
            "items",
            "delivery_address",
            "subtotal",
            "shipping_fee",
            "coupon_code",
            "coupon_name",
            "discount_type",
            "discount_value",
            "coupon_discount",
            "total",
            "payment_method",
            "payment_status",
            "created_at",
        ]

    def get_delivery_address(self, obj):
        return {
            "full_name": obj.full_name,
            "phone": obj.phone,
            "address_line1": obj.address_line1,
            "address_line2": obj.address_line2,
            "landmark": obj.landmark,
            "city": obj.city,
            "state": obj.state,
            "postal_code": obj.postal_code,
            "country": obj.country,
        }


class CheckoutItemSerializer(serializers.ModelSerializer):

    product_id = serializers.IntegerField(
        source="variant.product_id",
        read_only=True,
    )

    product_title = serializers.CharField(
        source="variant.product.title",
        read_only=True,
    )

    product_slug = serializers.CharField(
        source="variant.product.slug",
        read_only=True,
    )

    variant_id = serializers.IntegerField(
        source="variant.id",
        read_only=True,
    )

    variant_label = serializers.SerializerMethodField()

    main_image = serializers.SerializerMethodField()

    stock = serializers.IntegerField(
        source="variant.stock",
        read_only=True,
    )

    line_total = serializers.SerializerMethodField()

    class Meta:
        model = CheckoutItem
        fields = [
            "id",
            "product_id",
            "product_title",
            "product_slug",
            "variant_id",
            "variant_label",
            "main_image",
            "quantity",
            "unit_price",
            "mrp",
            "stock",
            "line_total",
        ]

    def get_variant_label(self, obj):
        variant = obj.variant

        return " : ".join(
            str(value)
            for value in [
                variant.type,
                variant.value,
            ]
            if value
        )

    def get_main_image(self, obj):
        media = next(
            (
                item
                for item in obj.variant.product.images.all()
                if item.is_available and item.is_main and item.file
            ),
            None,
        )

        if media is None:
            media = next(
                (
                    item
                    for item in obj.variant.product.images.all()
                    if item.is_available and item.file
                ),
                None,
            )

        if not media:
            return None

        request = self.context.get("request")
        url = media.file.url

        return request.build_absolute_uri(url) if request else url

    def get_line_total(self, obj):
        return f"{obj.unit_price * obj.quantity:.2f}"


class CheckoutSessionSerializer(serializers.ModelSerializer):

    items = CheckoutItemSerializer(many=True, read_only=True)

    subtotal = serializers.SerializerMethodField()

    item_count = serializers.SerializerMethodField()

    class Meta:
        model = CheckoutSession
        fields = [
            "id",
            "mode",
            "status",
            "items",
            "item_count",
            "subtotal",
            "expires_at",
            "created_at",
        ]

    def get_subtotal(self, obj):
        total = sum(
            (item.unit_price * item.quantity for item in obj.items.all()),
            Decimal("0.00"),
        )

        return f"{total:.2f}"

    def get_item_count(self, obj):
        return sum(item.quantity for item in obj.items.all())


class ReturnRequestSerializer(serializers.Serializer):
    reason = serializers.CharField(
        max_length=1000,
        trim_whitespace=True,
    )

    proof = serializers.FileField(
        required=False,
        allow_null=True,
    )

    refund_upi_id = serializers.CharField(
        required=True,
        allow_blank=False,
        max_length=255,
        trim_whitespace=True,
    )

    def validate_reason(self, value):
        if not value.strip():
            raise serializers.ValidationError("Please provide a return reason.")

        return value

    def validate_refund_upi_id(self, value):
        if not value.strip():
            raise serializers.ValidationError("Please provide your UPI ID.")

        return value

    def validate_proof(self, value):
        if not value:
            return value

        allowed_extensions = [".jpg", ".jpeg", ".png", ".pdf"]
        filename = value.name.lower()

        if not any(filename.endswith(ext) for ext in allowed_extensions):
            raise serializers.ValidationError(
                "Only JPG, JPEG, PNG and PDF files are allowed."
            )

        if value.size > 5 * 1024 * 1024:
            raise serializers.ValidationError("Proof file size cannot exceed 5 MB.")

        allowed_types = [
            "image/jpeg",
            "image/png",
            "application/pdf",
        ]

        if value.content_type not in allowed_types:
            raise serializers.ValidationError("Unsupported proof file type.")

        return value


class SubmitReviewSerializer(serializers.Serializer):
    rating = serializers.IntegerField(min_value=1, max_value=5)

    review = serializers.CharField(
        max_length=2000,
        trim_whitespace=True,
    )


class ContactMessageCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = ContactMessage
        fields = [
            "id",
            "name",
            "email",
            "phone",
            "topic",
            "message",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def validate_name(self, value):
        value = value.strip()

        if len(value) < 2:
            raise serializers.ValidationError(
                "Name must contain at least 2 characters."
            )

        return value

    def validate_message(self, value):
        value = value.strip()

        if len(value) < 5:
            raise serializers.ValidationError(
                "Message must contain at least 5 characters."
            )

        return value

    def validate_phone(self, value):
        return value.strip()
