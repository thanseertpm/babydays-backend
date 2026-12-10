from django.contrib.auth import get_user_model
from django.utils import timezone

from rest_framework import serializers

from catalog.models import Banner, Shop
from catalog.serializers import (
    CategorySerializer,
    ProductSerializer,
    ProductVariantSerializer,
)
from user.models import ContactMessage, Order, OrderItem

from .models import ContactReply, Coupon, CouponUsage

User = get_user_model()


class AdminBannerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Banner
        fields = [
            "id",
            "caption",
            "title",
            "description",
            "cta_text",
            "cta_url",
            "image",
            "is_active",
            "display_order",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
        ]

    def validate_title(self, value):
        value = value.strip()

        if not value:
            raise serializers.ValidationError("Banner title is required.")

        return value

    def validate_cta_text(self, value):
        value = value.strip()

        if not value:
            raise serializers.ValidationError("Button text is required.")

        return value

    def validate_cta_url(self, value):
        value = value.strip()

        if not value:
            raise serializers.ValidationError("Button URL is required.")

        return value


class AdminUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "is_active",
            "is_staff",
            "is_superuser",
            "date_joined",
        ]
        read_only_fields = fields


class AdminCategorySerializer(CategorySerializer):
    title = serializers.CharField(
        required=True,
        allow_blank=False,
        trim_whitespace=True,
    )

    def validate_title(self, value):
        if len(value) < 3:
            raise serializers.ValidationError(
                "Category title must contain at least 3 characters."
            )

        if sum(char.isalpha() for char in value) < 3:
            raise serializers.ValidationError(
                "Category title must contain at least 3 alphabetic characters."
            )

        return value


class AdminProductSerializer(ProductSerializer):
    title = serializers.CharField(
        required=True,
        allow_blank=False,
        trim_whitespace=True,
    )

    def validate_title(self, value):
        if len(value) < 3:
            raise serializers.ValidationError(
                "Product title must contain at least 3 characters."
            )

        if sum(char.isalpha() for char in value) < 3:
            raise serializers.ValidationError(
                "Product title must contain at least 3 alphabetic characters."
            )

        return value


class AdminProductVariantSerializer(ProductVariantSerializer):

    def validate(self, attrs):
        mrp = attrs.get(
            "mrp",
            getattr(self.instance, "mrp", None),
        )

        price = attrs.get(
            "price",
            getattr(self.instance, "price", None),
        )

        stock = attrs.get(
            "stock",
            getattr(self.instance, "stock", None),
        )

        # MRP cannot be negative.
        if mrp is not None and mrp < 0:
            raise serializers.ValidationError({"mrp": "MRP cannot be less than zero."})

        # Selling price cannot be negative.
        if price is not None and price < 0:
            raise serializers.ValidationError(
                {"price": "Selling price cannot be less than zero."}
            )

        # Selling price cannot exceed MRP.
        if mrp is not None and price is not None and price > mrp:
            raise serializers.ValidationError(
                {"price": "Selling price cannot be greater than MRP."}
            )

        # Stock cannot be negative.
        if stock is not None and stock < 0:
            raise serializers.ValidationError(
                {"stock": "Stock cannot be less than zero."}
            )

        return attrs


class AdminOrderItemSerializer(serializers.ModelSerializer):
    variant_id = serializers.IntegerField(
        read_only=True,
        allow_null=True,
    )

    status_label = serializers.CharField(
        source="get_status_display",
        read_only=True,
    )

    return_status_label = serializers.CharField(
        source="get_return_status_display",
        read_only=True,
    )

    class Meta:
        model = OrderItem
        fields = [
            "id",
            "variant_id",
            "product_title",
            "variant_label",
            "product_image",
            "unit_price",
            "mrp",
            "quantity",
            "line_total",
            # Individual product status
            "status",
            "status_label",
            # Status timestamps
            "shipped_at",
            "delivered_at",
            "cancelled_at",
            # Return management
            "return_status",
            "return_status_label",
            "return_requested_at",
            "refund_upi_id",
            "return_reason",
            "return_reason_proof",
            "return_admin_note",
            "returned_at",
        ]

        read_only_fields = fields


class AdminOrderSerializer(serializers.ModelSerializer):
    customer = serializers.SerializerMethodField()
    items = AdminOrderItemSerializer(many=True, read_only=True)
    delivery_address = serializers.SerializerMethodField()
    item_count = serializers.SerializerMethodField()

    payment_method_label = serializers.CharField(
        source="get_payment_method_display",
        read_only=True,
    )

    payment_status_label = serializers.CharField(
        source="get_payment_status_display",
        read_only=True,
    )

    class Meta:
        model = Order
        fields = [
            "id",
            "order_number",
            "customer",
            # Delivery details
            "full_name",
            "phone",
            "delivery_address",
            # Order amounts
            "subtotal",
            "shipping_fee",
            "total",
            # Coupon details
            "coupon_code",
            "coupon_name",
            "discount_type",
            "discount_value",
            "coupon_discount",
            # Payment
            "payment_method",
            "payment_method_label",
            "payment_status",
            "payment_status_label",
            # Timestamps
            "created_at",
            "updated_at",
            # Items
            "item_count",
            "items",
        ]

        read_only_fields = fields

    def get_customer(self, obj):
        return {
            "id": obj.user_id,
            "username": obj.user.get_username(),
            "email": obj.user.email,
        }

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

    def get_item_count(self, obj):
        return sum(item.quantity for item in obj.items.all())


class AdminOrderItemRequestSerializer(AdminOrderItemSerializer):
    order_number = serializers.CharField(
        source="order.order_number",
        read_only=True,
    )

    customer_username = serializers.CharField(
        source="order.user.username",
        read_only=True,
    )

    customer_email = serializers.EmailField(
        source="order.user.email",
        read_only=True,
    )

    full_name = serializers.CharField(
        source="order.full_name",
        read_only=True,
    )

    phone = serializers.CharField(
        source="order.phone",
        read_only=True,
    )

    payment_method = serializers.CharField(
        source="order.payment_method",
        read_only=True,
    )

    payment_status = serializers.CharField(
        source="order.payment_status",
        read_only=True,
    )

    class Meta(AdminOrderItemSerializer.Meta):
        fields = [
            "order_number",
            "customer_username",
            "customer_email",
            "full_name",
            "phone",
            "payment_method",
            "payment_status",
            *AdminOrderItemSerializer.Meta.fields,
        ]
        read_only_fields = fields


class AdminOrderManageSerializer(serializers.ModelSerializer):

    class Meta:
        model = OrderItem
        fields = [
            "status",
            "return_status",
            "return_admin_note",
        ]

    def validate(self, attrs):
        item = self.instance

        new_status = attrs.get("status", item.status)
        new_return_status = attrs.get(
            "return_status",
            item.return_status,
        )

        # Do not modify cancelled or returned products.
        if item.status in [
            OrderItem.Status.CANCELLED,
            OrderItem.Status.RETURNED,
        ]:
            raise serializers.ValidationError("This product can no longer be modified.")

        # Validate product status progression.
        allowed_transitions = {
            OrderItem.Status.PLACED: [
                OrderItem.Status.SHIPPED,
            ],
            OrderItem.Status.SHIPPED: [
                OrderItem.Status.DELIVERED,
            ],
            OrderItem.Status.DELIVERED: [
                OrderItem.Status.RETURN_REQUESTED,
            ],
            OrderItem.Status.RETURN_REQUESTED: [
                OrderItem.Status.DELIVERED,
                OrderItem.Status.RETURNED,
            ],
        }

        if new_status != item.status:
            if new_status not in allowed_transitions.get(item.status, []):
                raise serializers.ValidationError(
                    {"status": "Invalid product status transition."}
                )

        # Customers must submit return requests.
        if (
            new_status == OrderItem.Status.RETURN_REQUESTED
            and item.status != OrderItem.Status.RETURN_REQUESTED
        ):
            raise serializers.ValidationError(
                {"status": "Return requests must be submitted by the customer."}
            )

        # Return decisions are available only for pending requests.
        if new_return_status != item.return_status:

            if (
                item.status != OrderItem.Status.RETURN_REQUESTED
                or item.return_status != OrderItem.ReturnStatus.PENDING
            ):
                raise serializers.ValidationError(
                    {"return_status": "This product has no pending return request."}
                )

            if new_return_status not in [
                OrderItem.ReturnStatus.APPROVED,
                OrderItem.ReturnStatus.REJECTED,
            ]:
                raise serializers.ValidationError(
                    {"return_status": "Invalid return decision."}
                )

        # A rejected return must restore the product status to delivered.
        if (
            new_return_status == OrderItem.ReturnStatus.REJECTED
            and new_status != OrderItem.Status.DELIVERED
        ):
            raise serializers.ValidationError(
                {
                    "status": "A rejected return must restore the product to delivered status."
                }
            )

        # A returned product must have an approved return.
        if new_status == OrderItem.Status.RETURNED:
            if (
                item.return_status != OrderItem.ReturnStatus.APPROVED
                and new_return_status != OrderItem.ReturnStatus.APPROVED
            ):
                raise serializers.ValidationError(
                    {"status": "Approve the return before completing it."}
                )

        return attrs


class CouponSerializer(serializers.ModelSerializer):
    total_used = serializers.SerializerMethodField()
    remaining_uses = serializers.SerializerMethodField()

    class Meta:
        model = Coupon
        fields = [
            "id",
            "code",
            "name",
            "description",
            "discount_type",
            "discount_value",
            "min_order_amount",
            "max_discount",
            "start_date",
            "end_date",
            "usage_limit",
            "usage_limit_per_user",
            "first_order_only",
            "is_active",
            "is_public",
            "total_used",
            "remaining_uses",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "total_used",
            "remaining_uses",
            "created_at",
            "updated_at",
        ]

    def validate_code(self, value):
        return value.strip().upper()

    def validate(self, attrs):
        instance = self.instance

        start_date = attrs.get(
            "start_date",
            getattr(instance, "start_date", None),
        )
        end_date = attrs.get(
            "end_date",
            getattr(instance, "end_date", None),
        )
        discount_type = attrs.get(
            "discount_type",
            getattr(instance, "discount_type", None),
        )
        discount_value = attrs.get(
            "discount_value",
            getattr(instance, "discount_value", None),
        )
        max_discount = attrs.get(
            "max_discount",
            getattr(instance, "max_discount", None),
        )
        min_order_amount = attrs.get(
            "min_order_amount",
            getattr(instance, "min_order_amount", None),
        )

        if start_date and end_date and end_date <= start_date:
            raise serializers.ValidationError(
                {"end_date": "End date must be after start date."}
            )

        if discount_value is not None and discount_value <= 0:
            raise serializers.ValidationError(
                {"discount_value": "Discount must be greater than zero."}
            )

            # Fixed discount must be lower than the minimum order amount.
            if (
                discount_type == "fixed"
                and discount_value is not None
                and min_order_amount is not None
                and discount_value >= min_order_amount
            ):
                raise serializers.ValidationError(
                    {
                        "discount_value": (
                            "Fixed discount must be lower than the minimum order amount."
                        )
                    }
                )

        if discount_type == "percentage" and discount_value > 100:
            raise serializers.ValidationError(
                {"discount_value": "Percentage cannot exceed 100."}
            )

        if max_discount is not None and max_discount <= 0:
            raise serializers.ValidationError(
                {"max_discount": "Maximum discount must be greater than zero."}
            )

        if (
            attrs.get(
                "usage_limit_per_user", getattr(instance, "usage_limit_per_user", 1)
            )
            < 1
        ):
            raise serializers.ValidationError(
                {"usage_limit_per_user": "Per-user usage limit must be at least 1."}
            )

        return attrs

    def get_total_used(self, obj):
        return obj.usages.count()

    def get_remaining_uses(self, obj):
        if obj.usage_limit is None:
            return None

        return max(obj.usage_limit - obj.usages.count(), 0)


class CouponUsageSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)
    coupon_code = serializers.CharField(source="coupon.code", read_only=True)
    order_number = serializers.CharField(
        source="order.order_number",
        read_only=True,
    )

    class Meta:
        model = CouponUsage
        fields = [
            "id",
            "coupon_code",
            "username",
            "order_number",
            "discount_amount",
            "used_at",
        ]


class ContactReplySerializer(serializers.ModelSerializer):

    admin_name = serializers.CharField(
        source="admin.username",
        read_only=True,
    )

    class Meta:
        model = ContactReply
        fields = [
            "id",
            "message",
            "admin_name",
            "created_at",
        ]


class ContactMessageAdminSerializer(serializers.ModelSerializer):

    replies = ContactReplySerializer(many=True, read_only=True)

    class Meta:
        model = ContactMessage
        fields = [
            "id",
            "user",
            "name",
            "email",
            "phone",
            "topic",
            "message",
            "status",
            "created_at",
            "updated_at",
            "replies",
        ]


class ContactReplyCreateSerializer(serializers.Serializer):

    message = serializers.CharField(
        min_length=2,
        max_length=10000,
        trim_whitespace=True,
    )


class ShopSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shop
        fields = [
            "id",
            "name",
            "logo",
            "email",
            "phone",
            "visit_from",
            "visit_to",
            "visit_time_start",
            "visit_time_end",
            "location",
            "direction_link",
            "instagram",
            "facebook",
            "youtube",
            "created_at",
            "updated_at",
        ]

        read_only_fields = ["id", "created_at", "updated_at"]

    def validate(self, attrs):
        valid_days = [
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        ]

        instance = self.instance

        visit_from = attrs.get("visit_from", getattr(instance, "visit_from", "monday"))
        visit_to = attrs.get("visit_to", getattr(instance, "visit_to", "saturday"))

        if visit_from not in valid_days:
            raise serializers.ValidationError(
                {"visit_from": "Select a valid starting day."}
            )

        if visit_to not in valid_days:
            raise serializers.ValidationError(
                {"visit_to": "Select a valid ending day."}
            )

        start_time = attrs.get(
            "visit_time_start", getattr(instance, "visit_time_start", None)
        )
        end_time = attrs.get(
            "visit_time_end", getattr(instance, "visit_time_end", None)
        )

        if start_time and end_time and start_time >= end_time:
            raise serializers.ValidationError(
                {"visit_time_end": "End time must be later than start time."}
            )

        return attrs
