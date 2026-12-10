from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import models, transaction
from django.db.models import Avg, Count, Prefetch, Q, Sum
from django.db.models.functions import TruncDate, TruncMonth, TruncYear
from django.shortcuts import get_object_or_404
from django.utils import timezone

from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.models import (
    Banner,
    Category,
    Product,
    ProductMedia,
    ProductVariant,
    Shop,
)
from user.models import Order, OrderItem

from .models import (
    ContactMessage,
    ContactReply,
    Coupon,
    CouponUsage,
)
from .pagination import AdminCategoryPagination, AdminPagination
from .serializers import (
    AdminBannerSerializer,
    AdminCategorySerializer,
    AdminOrderManageSerializer,
    AdminOrderSerializer,
    AdminOrderItemRequestSerializer,
    AdminProductSerializer,
    AdminProductVariantSerializer,
    AdminUserSerializer,
    ContactMessageAdminSerializer,
    ContactReplyCreateSerializer,
    CouponSerializer,
    CouponUsageSerializer,
    ShopSerializer,
)

User = get_user_model()

PARSERS = [JSONParser, FormParser, MultiPartParser]


def api_response(message, data=None, http_status=status.HTTP_200_OK):
    return Response(
        {
            "success": True,
            "message": message,
            "data": data,
        },
        status=http_status,
    )


def api_error(message, data=None, http_status=status.HTTP_400_BAD_REQUEST):
    return Response(
        {
            "success": False,
            "message": message,
            "data": data,
        },
        status=http_status,
    )


def set_product_main_image(
    product, image_id=None, new_image_index=None, uploaded_images=None
):
    """
    Set the selected product image as the main image.
    Supports both existing images and newly uploaded images.
    """

    main_image = None

    # Select an existing image.
    if image_id not in (None, ""):
        try:
            image_id = int(image_id)
        except (TypeError, ValueError):
            return "Invalid main image ID."

        main_image = ProductMedia.objects.filter(
            pk=image_id,
            product=product,
        ).first()

        if not main_image:
            return "Selected main image does not belong to this product."

    # Select a newly uploaded image.
    elif new_image_index not in (None, ""):
        try:
            new_image_index = int(new_image_index)
        except (TypeError, ValueError):
            return "Invalid new image index."

        if uploaded_images is None or not (0 <= new_image_index < len(uploaded_images)):
            return "Selected new main image does not exist."

        main_image = uploaded_images[new_image_index]

    if main_image:
        # Clear the previous main image.
        ProductMedia.objects.filter(
            product=product,
            is_main=True,
        ).update(is_main=False)

        # Set the selected image as main.
        ProductMedia.objects.filter(
            pk=main_image.pk,
        ).update(is_main=True)

    return None


class AdminMeView(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request):
        return api_response(
            "Admin access verified.",
            {
                "id": request.user.id,
                "username": request.user.get_username(),
                "is_staff": request.user.is_staff,
                "is_superuser": request.user.is_superuser,
            },
        )


# ---------------- USERS ----------------


class AdminUserListView(APIView):
    permission_classes = [IsAdminUser]
    pagination_class = AdminPagination

    def get(self, request):
        # Base queryset: exclude admin accounts.
        base_users = User.objects.filter(
            is_staff=False,
            is_superuser=False,
        )

        # Global statistics (not affected by search or filters).
        user_stats = base_users.aggregate(
            total=Count("id"),
            active=Count("id", filter=Q(is_active=True)),
            blocked=Count("id", filter=Q(is_active=False)),
        )

        users = base_users.all()

        # Backend search.
        search = request.query_params.get("search", "").strip()

        if search:
            search_filter = Q(username__icontains=search) | Q(email__icontains=search)

            if search.isdigit():
                search_filter |= Q(pk=int(search))

            users = users.filter(search_filter)

        # Backend status filter.
        selected_status = request.query_params.get("status", "all").strip().lower()

        if selected_status not in {"all", "active", "blocked"}:
            return api_error(
                "Invalid user status.",
                {"status": ["Choose one of: all, active, blocked."]},
            )

        if selected_status == "active":
            users = users.filter(is_active=True)

        elif selected_status == "blocked":
            users = users.filter(is_active=False)

        # Backend sorting.
        sort_by = request.query_params.get("sort", "joined_desc").strip().lower()

        sort_options = {
            "username_asc": ("username", "id"),
            "username_desc": ("-username", "-id"),
            "id_asc": ("id",),
            "id_desc": ("-id",),
            "joined_asc": ("date_joined", "id"),
            "joined_desc": ("-date_joined", "-id"),
        }

        if sort_by not in sort_options:
            return api_error(
                "Invalid sorting option.",
                {
                    "sort": [
                        "Choose one of: username_asc, username_desc, "
                        "id_asc, id_desc, joined_asc, joined_desc."
                    ]
                },
            )

        users = users.order_by(*sort_options[sort_by])

        # Backend pagination (after sorting).
        paginator = self.pagination_class()

        page = paginator.paginate_queryset(
            users,
            request,
            view=self,
        )

        serializer = AdminUserSerializer(page, many=True)

        return api_response(
            "Users fetched successfully.",
            {
                "count": paginator.page.paginator.count,
                "page_size": paginator.page.paginator.per_page,
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": serializer.data,
                "status_counts": user_stats,
            },
        )


class AdminUserBlockView(APIView):
    permission_classes = [IsAdminUser]

    def patch(self, request, user_id):
        user = get_object_or_404(User, pk=user_id)
        blocked = request.data.get("is_blocked")

        if not isinstance(blocked, bool):
            return api_error("'is_blocked' must be true or false.")

        if user.pk == request.user.pk:
            return api_error(
                "You cannot block your own account.",
                http_status=status.HTTP_403_FORBIDDEN,
            )

        if user.is_superuser:
            return api_error(
                "Superuser accounts cannot be blocked here.",
                http_status=status.HTTP_403_FORBIDDEN,
            )

        user.is_active = not blocked
        user.save(update_fields=["is_active"])

        return api_response(
            "User blocked successfully." if blocked else "User unblocked successfully.",
            {
                "id": user.pk,
                "username": user.get_username(),
                "is_active": user.is_active,
                "is_blocked": not user.is_active,
            },
        )


# ---------------- CATEGORIES ----------------


class AdminCategoryListCreateView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = PARSERS
    pagination_class = AdminCategoryPagination

    def get(self, request):
        categories = Category.objects.all()

        # Backend search (title only).
        search = request.query_params.get("search", "").strip()

        if search:
            categories = categories.filter(title__icontains=search)

        # Backend sorting.
        sort_by = request.query_params.get("sort", "created_desc").strip().lower()

        sort_options = {
            "id_asc": ("id",),
            "id_desc": ("-id",),
            "title_asc": ("title", "id"),
            "title_desc": ("-title", "-id"),
            "created_asc": ("created_at", "id"),
            "created_desc": ("-created_at", "-id"),
        }

        if sort_by not in sort_options:
            return api_error(
                "Invalid sorting option.",
                {
                    "sort": [
                        "Choose one of: id_asc, id_desc, "
                        "title_asc, title_desc, "
                        "created_asc, created_desc."
                    ]
                },
            )

        categories = categories.order_by(*sort_options[sort_by])

        # Backend pagination (after search and sorting).
        paginator = self.pagination_class()

        page = paginator.paginate_queryset(
            categories,
            request,
            view=self,
        )

        serializer = AdminCategorySerializer(
            page,
            many=True,
            context={"request": request},
        )

        return api_response(
            "Categories fetched successfully.",
            {
                "count": paginator.page.paginator.count,
                "page_size": paginator.page.paginator.per_page,
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": serializer.data,
            },
        )

    def post(self, request):
        title = request.data.get("title", "").strip()

        if not title:
            return api_error("Category name is required.")

        # Prevent duplicate category names, ignoring letter case.
        if Category.objects.filter(title__iexact=title).exists():
            return api_error(
                "A category with this name already exists.",
                {"title": ["This category name is already in use."]},
                status.HTTP_409_CONFLICT,
            )

        serializer = AdminCategorySerializer(
            data=request.data,
            context={"request": request},
        )

        if not serializer.is_valid():
            return api_error(
                "Category validation failed.",
                serializer.errors,
            )

        category = serializer.save()

        data = AdminCategorySerializer(
            category,
            context={"request": request},
        ).data

        return api_response(
            "Category created successfully.",
            data,
            status.HTTP_201_CREATED,
        )


class AdminCategoryDetailView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = PARSERS

    def get(self, request, pk):
        category = get_object_or_404(Category, pk=pk)
        data = AdminCategorySerializer(category, context={"request": request}).data
        return api_response("Category fetched successfully.", data)

    def patch(self, request, pk):
        category = get_object_or_404(Category, pk=pk)

        title = request.data.get("title")

        if title is not None:
            title = title.strip()

            if not title:
                return api_error("Category name cannot be empty.")

            duplicate_exists = (
                Category.objects.filter(title__iexact=title)
                .exclude(pk=category.pk)
                .exists()
            )

            if duplicate_exists:
                return api_error(
                    "A category with this name already exists.",
                    {"title": ["This category name is already in use."]},
                    status.HTTP_409_CONFLICT,
                )

        serializer = AdminCategorySerializer(
            category,
            data=request.data,
            partial=True,
            context={"request": request},
        )

        if not serializer.is_valid():
            return api_error(
                "Category validation failed.",
                serializer.errors,
            )

        category = serializer.save()

        data = AdminCategorySerializer(
            category,
            context={"request": request},
        ).data

        return api_response("Category updated successfully.", data)

    def delete(self, request, pk):
        category = get_object_or_404(Category, pk=pk)

        if category.products.exists():
            return api_error(
                "Move or delete this category's products first.",
                http_status=status.HTTP_409_CONFLICT,
            )

        category.delete()
        return api_response("Category deleted successfully.")


# ---------------- PRODUCTS ----------------


class AdminProductListCreateView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = PARSERS
    pagination_class = AdminPagination

    def get(self, request):
        products = Product.objects.select_related("category").prefetch_related(
            "images", "variants"
        )

        # Available filter options (independent of search and filters).
        brands = list(
            Product.objects.exclude(brand__isnull=True)
            .exclude(brand__exact="")
            .values_list("brand", flat=True)
            .distinct()
            .order_by("brand")
        )

        available_categories = list(
            Category.objects.order_by("title").values("id", "title")
        )

        # Backend search.
        search = request.query_params.get("search", "").strip()

        if search:
            products = products.filter(
                Q(title__icontains=search)
                | Q(brand__icontains=search)
                | Q(category__title__icontains=search)
            )

        # Category filter.
        category_id = request.query_params.get("category", "").strip()

        if category_id and category_id != "all":
            products = products.filter(category_id=category_id)

        # Brand filter.
        brand = request.query_params.get("brand", "").strip()

        if brand and brand != "all":
            products = products.filter(brand__iexact=brand)

        # Backend sorting.
        sort_by = request.query_params.get("sort", "newest").strip().lower()

        sort_options = {
            "newest": ("-created_at", "-id"),
            "oldest": ("created_at", "id"),
            "title_asc": ("title", "id"),
            "title_desc": ("-title", "-id"),
            "brand_asc": ("brand", "title", "id"),
            "brand_desc": ("-brand", "title", "id"),
        }

        if sort_by not in sort_options:
            return api_error(
                "Invalid sorting option.",
                {
                    "sort": [
                        "Choose one of: newest, oldest, title_asc, "
                        "title_desc, brand_asc, brand_desc."
                    ]
                },
            )

        products = products.order_by(*sort_options[sort_by])

        # Backend pagination.
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(
            products,
            request,
            view=self,
        )

        serializer = AdminProductSerializer(
            page,
            many=True,
            context={"request": request},
        )

        return api_response(
            "Products fetched successfully.",
            {
                "count": paginator.page.paginator.count,
                "page_size": paginator.page.paginator.per_page,
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": serializer.data,
                "filter_options": {
                    "brands": brands,
                    "categories": available_categories,
                },
            },
        )

    @transaction.atomic
    def post(self, request):
        product_data = request.data.copy()

        product_data.pop("images", None)

        main_image_id = request.data.get("main_image_id")

        main_image_new_index = request.data.get("main_image_new_index")

        product_data.pop("main_image_id", None)
        product_data.pop("main_image_new_index", None)
        uploaded_images = request.FILES.getlist("images")

        if len(uploaded_images) < 2:
            return api_error(
                "A product must have at least 2 images.",
                {"images": ["Upload at least 2 product images."]},
                status.HTTP_400_BAD_REQUEST,
            )

        serializer = AdminProductSerializer(
            data=product_data,
            context={"request": request},
        )

        if not serializer.is_valid():
            return api_error(
                "Product validation failed.",
                serializer.errors,
            )

        product = serializer.save()

        # Upload all new images in their original order.
        saved_images = []

        for image_file in uploaded_images:
            image = ProductMedia.objects.create(
                product=product,
                file=image_file,
            )
            saved_images.append(image)

        # Save the selected main image.
        error = set_product_main_image(
            product=product,
            new_image_index=main_image_new_index,
            uploaded_images=saved_images,
        )

        if error:
            return api_error(error)

        product = (
            Product.objects.select_related("category")
            .prefetch_related("images", "variants")
            .get(pk=product.pk)
        )

        response_data = AdminProductSerializer(
            product,
            context={"request": request},
        ).data

        return api_response(
            "Product created successfully.",
            response_data,
            status.HTTP_201_CREATED,
        )


class AdminProductDetailView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = PARSERS

    def get_product(self, pk):
        return get_object_or_404(
            Product.objects.select_related("category").prefetch_related(
                "images", "variants"
            ),
            pk=pk,
        )

    def get(self, request, pk):
        product = self.get_product(pk)
        data = AdminProductSerializer(product, context={"request": request}).data
        return api_response("Product fetched successfully.", data)

    @transaction.atomic
    def patch(self, request, pk):
        product = self.get_product(pk)

        product_data = request.data.copy()

        # Extract main image information before serializer validation.
        main_image_id = request.data.get("main_image_id")

        main_image_new_index = request.data.get("main_image_new_index")

        product_data.pop("main_image_id", None)
        product_data.pop("main_image_new_index", None)

        uploaded_images = request.FILES.getlist("images")

        # Count existing available images.
        existing_image_count = (
            product.images.filter(is_available=True).exclude(file="").count()
        )
        total_image_count = existing_image_count + len(uploaded_images)

        if total_image_count < 2:
            remaining_required = 2 - total_image_count

            return api_error(
                "A product must have at least 2 images.",
                {
                    "images": [
                        f"This product needs at least "
                        f"{remaining_required} more image(s)."
                    ]
                },
                status.HTTP_400_BAD_REQUEST,
            )

        serializer = AdminProductSerializer(
            product,
            data=product_data,
            partial=True,
            context={"request": request},
        )

        if not serializer.is_valid():
            return api_error(
                "Product validation failed.",
                serializer.errors,
            )

        product = serializer.save()

        # Upload newly added images.
        saved_images = []

        for image_file in uploaded_images:
            image = ProductMedia.objects.create(
                product=product,
                file=image_file,
            )
            saved_images.append(image)

        # Update the main image only when a selection was submitted.
        if main_image_id not in (None, "") or main_image_new_index not in (None, ""):
            error = set_product_main_image(
                product=product,
                image_id=main_image_id,
                new_image_index=main_image_new_index,
                uploaded_images=saved_images,
            )

            if error:
                return api_error(error)

        product = self.get_product(product.pk)

        data = AdminProductSerializer(
            product,
            context={"request": request},
        ).data

        return api_response(
            "Product updated successfully.",
            data,
        )

    def delete(self, request, pk):
        product = self.get_product(pk)
        product.delete()
        return api_response("Product deleted successfully.")


class AdminProductImageDeleteView(APIView):
    permission_classes = [IsAdminUser]

    @transaction.atomic
    def delete(self, request, image_id):
        image = get_object_or_404(
            ProductMedia.objects.select_related("product"),
            pk=image_id,
        )

        product = image.product

        # Count remaining available images after deletion.
        remaining_images = (
            product.images.filter(is_available=True)
            .exclude(file="")
            .exclude(pk=image.pk)
            .count()
        )

        if remaining_images < 2:
            return api_error(
                "A product must have at least 2 images.",
                {
                    "images": [
                        "You cannot delete this image because "
                        "the product must retain at least 2 images."
                    ]
                },
                status.HTTP_400_BAD_REQUEST,
            )

        image.delete()

        return api_response("Product image deleted successfully.")


# ---------------- VARIANTS ----------------


class AdminVariantListCreateView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = PARSERS

    def get(self, request, product_id):
        product = get_object_or_404(Product, pk=product_id)
        data = AdminProductVariantSerializer(product.variants.all(), many=True).data
        return api_response("Variants fetched successfully.", data)

    def post(self, request, product_id):
        product = get_object_or_404(Product, pk=product_id)
        serializer = AdminProductVariantSerializer(data=request.data)

        if not serializer.is_valid():
            return api_error("Variant validation failed.", serializer.errors)

        variant = serializer.save(product=product)
        return api_response(
            "Variant created successfully.",
            AdminProductVariantSerializer(variant).data,
            status.HTTP_201_CREATED,
        )


class AdminVariantDetailView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = PARSERS

    def patch(self, request, variant_id):
        variant = get_object_or_404(ProductVariant, pk=variant_id)
        serializer = AdminProductVariantSerializer(
            variant, data=request.data, partial=True
        )
        if not serializer.is_valid():
            return api_error("Variant validation failed.", serializer.errors)

        variant = serializer.save()
        return api_response(
            "Variant updated successfully.",
            AdminProductVariantSerializer(variant).data,
        )

    def delete(self, request, variant_id):
        variant = get_object_or_404(ProductVariant, pk=variant_id)
        variant.delete()
        return api_response("Variant deleted successfully.")


class AdminOrderListView(APIView):
    permission_classes = [IsAdminUser]
    pagination_class = AdminPagination

    DATE_FILTERS = {"all", "year", "month", "week", "day"}

    ORDERING_OPTIONS = {
        "newest": ("-created_at", "-id"),
        "oldest": ("created_at", "id"),
        "total_high": ("-total", "-created_at", "-id"),
        "total_low": ("total", "-created_at", "-id"),
    }

    def apply_date_filter(self, queryset, date_range):
        today = timezone.localdate()

        if date_range == "day":
            return queryset.filter(created_at__date=today)

        if date_range == "week":
            start_date = today - timedelta(days=today.weekday())
            return queryset.filter(
                created_at__date__gte=start_date,
                created_at__date__lte=today,
            )

        if date_range == "month":
            start_date = today.replace(day=1)
            return queryset.filter(
                created_at__date__gte=start_date,
                created_at__date__lte=today,
            )

        if date_range == "year":
            start_date = today.replace(month=1, day=1)
            return queryset.filter(
                created_at__date__gte=start_date,
                created_at__date__lte=today,
            )

        return queryset

    def get(self, request):
        orders = Order.objects.select_related("user").prefetch_related("items").all()

        # SEARCH
        search = request.query_params.get("search", "").strip()

        if search:
            orders = orders.filter(
                Q(order_number__icontains=search)
                | Q(full_name__icontains=search)
                | Q(phone__icontains=search)
                | Q(user__username__icontains=search)
                | Q(user__email__icontains=search)
            ).distinct()

        # DATE FILTER
        date_range = request.query_params.get("date_range", "all").strip().lower()

        if date_range not in self.DATE_FILTERS:
            return api_error(
                "Invalid date filter.",
                {
                    "date_range": [
                        f"Choose one of: {', '.join(sorted(self.DATE_FILTERS))}"
                    ]
                },
            )

        orders = self.apply_date_filter(orders, date_range)

        # PAYMENT MODE FILTER
        payment_mode = request.query_params.get("payment_mode", "all").strip().lower()

        if payment_mode not in {"all", "cod", "prepaid"}:
            return api_error(
                "Invalid payment mode.",
                {"payment_mode": ["Choose one of: all, cod, prepaid."]},
            )

        if payment_mode == "cod":
            orders = orders.filter(payment_method__iexact="cod")
        elif payment_mode == "prepaid":
            orders = orders.exclude(payment_method__iexact="cod")

        # STATUS COUNTS: count OrderItems, not parent Orders.
        matching_items = OrderItem.objects.filter(order__in=orders)

        status_counts = {
            row["status"]: row["total"]
            for row in (matching_items.values("status").annotate(total=Count("id")))
        }

        status_counts = {
            value: status_counts.get(value, 0)
            for value, label in OrderItem.Status.choices
        }

        # STATUS FILTER
        selected_status = request.query_params.get("status", "").strip().lower()

        valid_statuses = {value for value, label in OrderItem.Status.choices}

        if selected_status and selected_status not in valid_statuses:
            return api_error(
                "Invalid item status.",
                {"status": [f"Choose one of: {', '.join(sorted(valid_statuses))}"]},
            )

        if selected_status:
            orders = orders.filter(items__status=selected_status).distinct()

        # SORTING
        sort_by = request.query_params.get("sort", "newest").strip().lower()

        if sort_by not in self.ORDERING_OPTIONS:
            return api_error(
                "Invalid sorting option.",
                {"sort": [f"Choose one of: {', '.join(self.ORDERING_OPTIONS.keys())}"]},
            )

        orders = orders.order_by(*self.ORDERING_OPTIONS[sort_by])

        # PAGINATION
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(
            orders,
            request,
            view=self,
        )

        serializer = AdminOrderSerializer(
            page,
            many=True,
            context={"request": request},
        )

        return api_response(
            "Orders fetched successfully.",
            {
                "count": paginator.page.paginator.count,
                "page_size": paginator.page.paginator.per_page,
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": serializer.data,
                "status_counts": status_counts,
            },
        )


class AdminCouponListCreateView(APIView):
    permission_classes = [IsAdminUser]
    pagination_class = AdminPagination

    def get_queryset(self):
        return Coupon.objects.all()

    def get(self, request):
        coupons = self.get_queryset()

        # Search
        search = request.query_params.get("search", "").strip()

        if search:
            coupons = coupons.filter(
                Q(code__icontains=search)
                | Q(name__icontains=search)
                | Q(description__icontains=search)
            )

        # Sorting
        sort_by = request.query_params.get("sort", "created_desc").strip().lower()

        sort_options = {
            "created_desc": ("-created_at", "-id"),
            "created_asc": ("created_at", "id"),
            "code_asc": ("code", "id"),
            "code_desc": ("-code", "-id"),
            "name_asc": ("name", "id"),
            "name_desc": ("-name", "-id"),
            "discount_asc": ("discount_value", "id"),
            "discount_desc": ("-discount_value", "-id"),
            "id_asc": ("id",),
            "id_desc": ("-id",),
        }

        if sort_by not in sort_options:
            return api_error(
                "Invalid sorting option.",
                {
                    "sort": [
                        "Choose one of: created_desc, created_asc, "
                        "code_asc, code_desc, name_asc, name_desc, "
                        "discount_asc, discount_desc, id_asc, id_desc."
                    ]
                },
            )

        coupons = coupons.order_by(*sort_options[sort_by])

        # Pagination
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(
            coupons,
            request,
            view=self,
        )

        serializer = CouponSerializer(
            page,
            many=True,
            context={"request": request},
        )

        return api_response(
            "Coupons fetched successfully.",
            {
                "count": paginator.page.paginator.count,
                "page_size": paginator.page.paginator.per_page,
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": serializer.data,
            },
        )

    def post(self, request):
        serializer = CouponSerializer(
            data=request.data,
            context={"request": request},
        )

        if not serializer.is_valid():
            return api_error(
                "Coupon validation failed.",
                serializer.errors,
            )

        coupon = serializer.save()

        return api_response(
            "Coupon created successfully.",
            CouponSerializer(
                coupon,
                context={"request": request},
            ).data,
            status.HTTP_201_CREATED,
        )


class AdminCouponDetailView(APIView):
    permission_classes = [IsAdminUser]

    def get_coupon(self, pk):
        return get_object_or_404(Coupon, pk=pk)

    def get(self, request, pk):
        coupon = self.get_coupon(pk)

        return api_response(
            "Coupon fetched successfully.",
            CouponSerializer(
                coupon,
                context={"request": request},
            ).data,
        )

    def put(self, request, pk):
        coupon = self.get_coupon(pk)

        serializer = CouponSerializer(
            coupon,
            data=request.data,
            context={"request": request},
        )

        if not serializer.is_valid():
            return api_error(
                "Coupon validation failed.",
                serializer.errors,
            )

        coupon = serializer.save()

        return api_response(
            "Coupon updated successfully.",
            CouponSerializer(
                coupon,
                context={"request": request},
            ).data,
        )

    def patch(self, request, pk):
        coupon = self.get_coupon(pk)

        serializer = CouponSerializer(
            coupon,
            data=request.data,
            partial=True,
            context={"request": request},
        )

        if not serializer.is_valid():
            return api_error(
                "Coupon validation failed.",
                serializer.errors,
            )

        coupon = serializer.save()

        return api_response(
            "Coupon updated successfully.",
            CouponSerializer(
                coupon,
                context={"request": request},
            ).data,
        )

    def delete(self, request, pk):
        coupon = self.get_coupon(pk)

        if coupon.usages.exists():
            return api_error(
                "This coupon has already been used. "
                "Deactivate it instead of deleting it.",
                http_status=status.HTTP_400_BAD_REQUEST,
            )

        coupon.delete()

        return api_response(
            "Coupon deleted successfully.",
        )


# ---------------- COUPON USAGES ----------------


class AdminCouponUsageListView(APIView):
    permission_classes = [IsAdminUser]
    pagination_class = AdminPagination

    def get(self, request):
        usages = (
            CouponUsage.objects.select_related(
                "coupon",
                "user",
                "order",
            )
            .all()
            .order_by("-id")
        )

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(
            usages,
            request,
            view=self,
        )

        serializer = CouponUsageSerializer(
            page,
            many=True,
            context={"request": request},
        )

        return api_response(
            "Coupon usages fetched successfully.",
            {
                "count": paginator.page.paginator.count,
                "page_size": paginator.page.paginator.per_page,
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": serializer.data,
            },
        )


class AdminCouponUsageDetailView(APIView):
    permission_classes = [IsAdminUser]

    def get(self, request, pk):
        usage = get_object_or_404(
            CouponUsage.objects.select_related(
                "coupon",
                "user",
                "order",
            ),
            pk=pk,
        )

        return api_response(
            "Coupon usage fetched successfully.",
            CouponUsageSerializer(
                usage,
                context={"request": request},
            ).data,
        )


class AdminOrderManageView(APIView):
    permission_classes = [IsAdminUser]

    @transaction.atomic
    def patch(self, request, order_number, item_id):
        order = get_object_or_404(
            Order.objects.select_for_update(),
            order_number=order_number,
        )

        item = get_object_or_404(
            OrderItem.objects.select_for_update().filter(order=order),
            pk=item_id,
        )

        # This endpoint handles shipping and delivery only.
        if "return_status" in request.data:
            return api_error(
                "Use the return management endpoint to update return decisions."
            )

        new_status = request.data.get("status")

        if new_status not in [
            OrderItem.Status.SHIPPED,
            OrderItem.Status.DELIVERED,
        ]:
            return api_error(
                "Only shipped or delivered status can be set here.",
                {"status": ["Choose shipped or delivered."]},
            )

        serializer = AdminOrderManageSerializer(
            item,
            data={"status": new_status},
            partial=True,
        )

        if not serializer.is_valid():
            return api_error(
                "Product status validation failed.",
                serializer.errors,
            )

        item = serializer.save()

        now = timezone.now()

        if item.status == OrderItem.Status.SHIPPED and not item.shipped_at:
            item.shipped_at = now
            item.save(update_fields=["shipped_at"])

        elif item.status == OrderItem.Status.DELIVERED and not item.delivered_at:
            item.delivered_at = now
            item.save(update_fields=["delivered_at"])

        order = (
            Order.objects.select_related("user")
            .prefetch_related("items")
            .get(pk=order.pk)
        )

        return api_response(
            "Product status updated successfully.",
            AdminOrderSerializer(
                order,
                context={"request": request},
            ).data,
        )


class AdminContactListView(APIView):

    permission_classes = [IsAdminUser]

    def get(self, request):

        contacts = ContactMessage.objects.all()

        # Search
        search = request.query_params.get("search", "").strip()

        if search:
            contacts = contacts.filter(
                Q(name__icontains=search)
                | Q(email__icontains=search)
                | Q(topic__icontains=search)
                | Q(message__icontains=search)
            )

        # Status filter
        contact_status = request.query_params.get("status", "").strip()

        if contact_status:
            contacts = contacts.filter(status=contact_status)

        # Topic filter
        topic = request.query_params.get("topic", "").strip()

        if topic:
            contacts = contacts.filter(topic=topic)

        serializer = ContactMessageAdminSerializer(
            contacts,
            many=True,
        )

        return api_response(
            "Contact enquiries retrieved successfully.",
            serializer.data,
        )


class AdminContactReplyView(APIView):

    permission_classes = [IsAdminUser]

    def post(self, request, contact_id):

        contact = get_object_or_404(
            ContactMessage,
            id=contact_id,
        )

        serializer = ContactReplyCreateSerializer(data=request.data)

        if not serializer.is_valid():
            return api_error(
                "Invalid reply.",
                serializer.errors,
            )

        reply_text = serializer.validated_data["message"]

        subject = f"Re: Your Aura Fashions enquiry - #{contact.id}"

        email_message = f"""
    Hello {contact.name},

    Thank you for contacting Aura Fashions.

    Our team has responded to your enquiry:

    {reply_text}

    Original enquiry:
    {contact.message}

    Topic: {contact.topic}

    If you need further assistance, feel free to contact us again.

    Best regards,
    Aura Fashions Support Team
    """

        try:
            sent_count = send_mail(
                subject=subject,
                message=email_message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[contact.email],
                fail_silently=False,
            )

            if sent_count != 1:
                raise RuntimeError("Email was not accepted for delivery.")

        except Exception:
            return api_error(
                "Unable to send the reply email. Please try again.",
                http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        with transaction.atomic():

            reply = ContactReply.objects.create(
                contact=contact,
                admin=request.user,
                message=reply_text,
            )

            contact.status = "replied"
            contact.save(update_fields=["status", "updated_at"])

        return api_response(
            "Reply sent successfully.",
            {
                "reply_id": reply.id,
                "contact_id": contact.id,
                "status": contact.status,
                "created_at": reply.created_at,
            },
            status.HTTP_201_CREATED,
        )


class AdminDashboardAnalyticsView(APIView):
    permission_classes = [IsAdminUser]

    def get_date_range(self, request):
        today = timezone.localdate()
        period = request.query_params.get("period", "all")

        if period == "all":
            first_order = Order.objects.order_by("created_at").first()

            start_date = (
                timezone.localtime(first_order.created_at).date()
                if first_order
                else today
            )
            end_date = today

        elif period == "today":
            start_date = today
            end_date = today

        elif period == "7d":
            start_date = today - timedelta(days=6)
            end_date = today

        elif period == "30d":
            start_date = today - timedelta(days=29)
            end_date = today

        elif period == "month":
            start_date = today.replace(day=1)
            end_date = today

        elif period == "year":
            start_date = today.replace(month=1, day=1)
            end_date = today

        elif period == "custom":
            start_value = request.query_params.get("start_date")
            end_value = request.query_params.get("end_date")

            try:
                start_date = date.fromisoformat(start_value)
                end_date = date.fromisoformat(end_value)
            except (TypeError, ValueError):
                return None, None, "Please provide valid start_date and end_date."

            if start_date > end_date:
                return None, None, "Start date cannot be after end date."

            if end_date > today:
                return None, None, "End date cannot be in the future."

        else:
            return None, None, "Invalid analytics period."

        return start_date, end_date, None

    @staticmethod
    def money(value):
        return str(value or Decimal("0.00"))

    def get(self, request):
        start_date, end_date, error = self.get_date_range(request)

        if error:
            return api_error(error)

        # Filter parent orders by order creation date.
        if request.query_params.get("period", "all") == "all":
            orders = Order.objects.all()
        else:
            orders = Order.objects.filter(
                created_at__date__range=(start_date, end_date)
            )

        # Lifecycle statistics belong to OrderItem.
        items = OrderItem.objects.filter(order__in=orders)

        delivered = items.filter(status=OrderItem.Status.DELIVERED)

        paid_delivered = delivered.filter(
            order__payment_status=Order.PaymentStatus.PAID
        )

        pending = items.filter(
            status__in=[
                OrderItem.Status.PLACED,
                OrderItem.Status.SHIPPED,
            ]
        )

        cancelled = items.filter(status=OrderItem.Status.CANCELLED)
        returned = items.filter(status=OrderItem.Status.RETURNED)
        return_requested = items.filter(status=OrderItem.Status.RETURN_REQUESTED)

        def item_sales(queryset):
            return queryset.aggregate(amount=Sum("line_total"))["amount"] or Decimal(
                "0.00"
            )

        total_orders = orders.count()
        delivered_order_count = delivered.values("order_id").distinct().count()

        average_order_value = (
            orders.aggregate(amount=Avg("total"))["amount"]
            if total_orders
            else Decimal("0.00")
        )

        summary = {
            "total_orders": total_orders,
            "delivered_orders": delivered_order_count,
            "delivered_sales": self.money(item_sales(delivered)),
            "paid_revenue": self.money(item_sales(paid_delivered)),
            "pending_sales": self.money(item_sales(pending)),
            "cancelled_sales": self.money(item_sales(cancelled)),
            "returned_sales": self.money(item_sales(returned)),
            "average_order_value": self.money(average_order_value),
            "return_requested_orders": (
                return_requested.values("order_id").distinct().count()
            ),
        }

        # Item status breakdown.
        status_breakdown = []

        for value, label in OrderItem.Status.choices:
            queryset = items.filter(status=value)

            status_breakdown.append(
                {
                    "status": value,
                    "label": label,
                    "count": queryset.count(),
                    "sales": self.money(item_sales(queryset)),
                }
            )

        # Payment method breakdown remains parent Order-level.
        payment_methods = []

        for value, label in Order.PaymentMethod.choices:
            queryset = orders.filter(payment_method=value)

            payment_methods.append(
                {
                    "method": value,
                    "label": label,
                    "count": queryset.count(),
                    "sales": self.money(
                        queryset.aggregate(amount=Sum("total"))["amount"]
                    ),
                }
            )

        # Payment status breakdown remains parent Order-level.
        payment_statuses = []

        for value, label in Order.PaymentStatus.choices:
            queryset = orders.filter(payment_status=value)

            payment_statuses.append(
                {
                    "status": value,
                    "label": label,
                    "count": queryset.count(),
                    "sales": self.money(
                        queryset.aggregate(amount=Sum("total"))["amount"]
                    ),
                }
            )

        # Chart grouping.
        date_difference = (end_date - start_date).days

        if date_difference <= 90:
            trunc_function = TruncDate
            grouping = "daily"
        elif date_difference <= 730:
            trunc_function = TruncMonth
            grouping = "monthly"
        else:
            trunc_function = TruncYear
            grouping = "yearly"

        # Delivered item sales grouped by parent order creation date.
        trend_rows = (
            delivered.annotate(period=trunc_function("order__created_at"))
            .values("period")
            .annotate(
                sales=Sum("line_total"),
                paid_revenue=Sum(
                    "line_total",
                    filter=Q(order__payment_status=Order.PaymentStatus.PAID),
                ),
                order_count=Count("order_id", distinct=True),
            )
            .order_by("period")
        )

        revenue_trend = []

        for row in trend_rows:
            revenue_trend.append(
                {
                    "date": row["period"].strftime("%Y-%m-%d"),
                    "sales": self.money(row["sales"]),
                    "paid_revenue": self.money(row["paid_revenue"]),
                    "orders": row["order_count"],
                }
            )

        # Top products by quantity sold in delivered items.
        top_products = (
            delivered.values("product_title")
            .annotate(
                quantity_sold=Sum("quantity"),
                sales=Sum("line_total"),
            )
            .order_by("-quantity_sold", "-sales")[:10]
        )

        product_data = [
            {
                "product_title": row["product_title"],
                "quantity_sold": row["quantity_sold"],
                "sales": self.money(row["sales"]),
            }
            for row in top_products
        ]

        return api_response(
            "Analytics fetched successfully.",
            {
                "date_range": {
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                    "period": request.query_params.get("period", "all"),
                    "grouping": grouping,
                },
                "summary": summary,
                "revenue_trend": revenue_trend,
                "status_breakdown": status_breakdown,
                "payment_methods": payment_methods,
                "payment_statuses": payment_statuses,
                "top_products": product_data,
            },
        )


class AdminReturnRequestListView(APIView):
    permission_classes = [IsAdminUser]
    pagination_class = AdminPagination

    def get(self, request):
        return_statuses = [
            OrderItem.ReturnStatus.PENDING,
            OrderItem.ReturnStatus.APPROVED,
            OrderItem.ReturnStatus.COMPLETED,
            OrderItem.ReturnStatus.REJECTED,
        ]

        selected_status = (
            request.query_params.get("return_status", "all").strip().lower()
        )

        valid_statuses = {"all", *return_statuses}

        if selected_status not in valid_statuses:
            return api_error(
                "Invalid return status.",
                {
                    "return_status": [
                        "Choose all, pending, approved, completed or rejected."
                    ]
                },
            )

        # Each result represents one OrderItem.
        returns = OrderItem.objects.filter(
            return_status__in=return_statuses
        ).select_related(
            "order",
            "order__user",
            "variant",
        )

        # Status filter.
        if selected_status != "all":
            returns = returns.filter(return_status=selected_status)

        # Search.
        search = request.query_params.get("search", "").strip()

        if search:
            returns = returns.filter(
                Q(order__order_number__icontains=search)
                | Q(order__full_name__icontains=search)
                | Q(order__phone__icontains=search)
                | Q(order__user__username__icontains=search)
                | Q(order__user__email__icontains=search)
                | Q(product_title__icontains=search)
                | Q(return_reason__icontains=search)
                | Q(refund_upi_id__icontains=search)
            )

        # Counts are independent of the selected status/search.
        status_counts = {
            row["return_status"]: row["total"]
            for row in (
                OrderItem.objects.filter(return_status__in=return_statuses)
                .values("return_status")
                .annotate(total=Count("id"))
            )
        }

        status_counts = {
            value: status_counts.get(value, 0) for value in return_statuses
        }

        returns = returns.order_by(
            "-return_requested_at",
            "-id",
        )

        # Pagination.
        paginator = self.pagination_class()

        page = paginator.paginate_queryset(
            returns,
            request,
            view=self,
        )

        serializer = AdminOrderItemRequestSerializer(
            page,
            many=True,
            context={"request": request},
        )

        return api_response(
            "Return requests fetched successfully.",
            {
                "count": paginator.page.paginator.count,
                "page_size": paginator.page.paginator.per_page,
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": serializer.data,
                "status_counts": status_counts,
            },
        )


class AdminReturnRequestManageView(APIView):
    permission_classes = [IsAdminUser]

    @transaction.atomic
    def patch(self, request, order_number, item_id):
        order = get_object_or_404(
            Order.objects.select_for_update(),
            order_number=order_number,
        )

        item = get_object_or_404(
            OrderItem.objects.select_for_update().filter(order=order),
            pk=item_id,
        )

        action = request.data.get("action", "").strip().lower()
        admin_note = request.data.get("return_admin_note", "")

        if not isinstance(admin_note, str):
            return api_error("Admin note must be valid text.")

        admin_note = admin_note.strip()

        if action not in {"approve", "reject", "received"}:
            return api_error(
                "Invalid return action.",
                {"action": ["Choose approve, reject or received."]},
            )

        # APPROVE / REJECT
        if action in {"approve", "reject"}:

            if (
                item.status != OrderItem.Status.RETURN_REQUESTED
                or item.return_status != OrderItem.ReturnStatus.PENDING
            ):
                return api_error(
                    "Only pending return requests can be approved or rejected.",
                    http_status=status.HTTP_409_CONFLICT,
                )

            if action == "approve":
                item.return_status = OrderItem.ReturnStatus.APPROVED

            else:
                item.return_status = OrderItem.ReturnStatus.REJECTED

                # Customer keeps the delivered product.
                item.status = OrderItem.Status.DELIVERED

            item.return_admin_note = admin_note

            item.save(
                update_fields=[
                    "status",
                    "return_status",
                    "return_admin_note",
                ]
            )

        # MARK AS RECEIVED
        elif action == "received":

            if (
                item.status != OrderItem.Status.RETURN_REQUESTED
                or item.return_status != OrderItem.ReturnStatus.APPROVED
            ):
                return api_error(
                    "Only approved returns can be marked as received.",
                    http_status=status.HTTP_409_CONFLICT,
                )

            # Lock and restore stock for this returned product only.
            if item.variant_id:
                variant = get_object_or_404(
                    ProductVariant.objects.select_for_update(),
                    pk=item.variant_id,
                )

                variant.stock += item.quantity
                variant.save(update_fields=["stock"])

            item.status = OrderItem.Status.RETURNED
            item.return_status = OrderItem.ReturnStatus.COMPLETED
            item.returned_at = timezone.now()

            if admin_note:
                item.return_admin_note = admin_note

            item.save(
                update_fields=[
                    "status",
                    "returned_at",
                    "return_status",
                    "return_admin_note",
                ]
            )

        # Return the updated item for every action.
        item = OrderItem.objects.select_related(
            "order",
            "order__user",
            "variant",
        ).get(pk=item.pk)

        return api_response(
            "Return request updated successfully.",
            AdminOrderItemRequestSerializer(
                item,
                context={"request": request},
            ).data,
        )


# ---------------- BANNERS ----------------


class AdminBannerListCreateView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = PARSERS
    pagination_class = AdminPagination

    def get(self, request):
        banners = Banner.objects.all()

        # Search
        search = request.query_params.get("search", "").strip()

        if search:
            banners = banners.filter(
                Q(title__icontains=search)
                | Q(caption__icontains=search)
                | Q(description__icontains=search)
            )

        # Active filter
        selected_status = request.query_params.get("status", "all").strip().lower()

        if selected_status not in {"all", "active", "inactive"}:
            return api_error(
                "Invalid banner status.",
                {"status": ["Choose all, active or inactive."]},
            )

        if selected_status == "active":
            banners = banners.filter(is_active=True)

        elif selected_status == "inactive":
            banners = banners.filter(is_active=False)

        # Sorting
        sort_by = (
            request.query_params.get(
                "sort",
                "display_asc",
            )
            .strip()
            .lower()
        )

        sort_options = {
            "display_asc": ("display_order", "-created_at"),
            "display_desc": ("-display_order", "-created_at"),
            "newest": ("-created_at", "-id"),
            "oldest": ("created_at", "id"),
            "title_asc": ("title", "id"),
            "title_desc": ("-title", "-id"),
        }

        if sort_by not in sort_options:
            return api_error(
                "Invalid sorting option.",
                {
                    "sort": [
                        "Choose display_asc, display_desc, newest, "
                        "oldest, title_asc or title_desc."
                    ]
                },
            )

        banners = banners.order_by(*sort_options[sort_by])

        # Pagination
        paginator = self.pagination_class()

        page = paginator.paginate_queryset(
            banners,
            request,
            view=self,
        )

        serializer = AdminBannerSerializer(
            page,
            many=True,
            context={"request": request},
        )

        return api_response(
            "Banners fetched successfully.",
            {
                "count": paginator.page.paginator.count,
                "page_size": paginator.page.paginator.per_page,
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": serializer.data,
            },
        )

    def post(self, request):
        serializer = AdminBannerSerializer(
            data=request.data,
            context={"request": request},
        )

        if not serializer.is_valid():
            return api_error(
                "Banner validation failed.",
                serializer.errors,
            )

        banner = serializer.save()

        return api_response(
            "Banner created successfully.",
            AdminBannerSerializer(
                banner,
                context={"request": request},
            ).data,
            status.HTTP_201_CREATED,
        )


class AdminBannerDetailView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = PARSERS

    def get_banner(self, pk):
        return get_object_or_404(Banner, pk=pk)

    def get(self, request, pk):
        banner = self.get_banner(pk)

        return api_response(
            "Banner fetched successfully.",
            AdminBannerSerializer(
                banner,
                context={"request": request},
            ).data,
        )

    def patch(self, request, pk):
        banner = self.get_banner(pk)

        serializer = AdminBannerSerializer(
            banner,
            data=request.data,
            partial=True,
            context={"request": request},
        )

        if not serializer.is_valid():
            return api_error(
                "Banner validation failed.",
                serializer.errors,
            )

        banner = serializer.save()

        return api_response(
            "Banner updated successfully.",
            AdminBannerSerializer(
                banner,
                context={"request": request},
            ).data,
        )

    def delete(self, request, pk):
        banner = self.get_banner(pk)
        banner.delete()

        return api_response("Banner deleted successfully.")


class AdminShopView(APIView):
    permission_classes = [IsAdminUser]
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    def get(self, request):
        shop = Shop.objects.filter(pk=1).first()

        if not shop:
            return Response(
                {
                    "success": True,
                    "message": "Shop information not created yet.",
                    "data": None,
                }
            )

        serializer = ShopSerializer(
            shop,
            context={"request": request},
        )

        return Response(
            {
                "success": True,
                "message": "Shop information retrieved successfully.",
                "data": serializer.data,
            }
        )

    def post(self, request):
        if Shop.objects.filter(pk=1).exists():
            return Response(
                {
                    "success": False,
                    "message": "Shop information already exists. Use update instead.",
                    "data": None,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = ShopSerializer(
            data=request.data,
            context={"request": request},
        )

        if serializer.is_valid():
            serializer.save(id=1)

            return Response(
                {
                    "success": True,
                    "message": "Shop information created successfully.",
                    "data": serializer.data,
                },
                status=status.HTTP_201_CREATED,
            )

        return Response(
            {
                "success": False,
                "message": "Invalid shop information.",
                "data": serializer.errors,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    def patch(self, request):
        shop = Shop.objects.filter(pk=1).first()

        if not shop:
            return Response(
                {
                    "success": False,
                    "message": "Shop information does not exist. Create it first.",
                    "data": None,
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        serializer = ShopSerializer(
            shop,
            data=request.data,
            partial=True,
            context={"request": request},
        )

        if serializer.is_valid():
            serializer.save()

            return Response(
                {
                    "success": True,
                    "message": "Shop information updated successfully.",
                    "data": serializer.data,
                }
            )

        return Response(
            {
                "success": False,
                "message": "Invalid shop information.",
                "data": serializer.errors,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )


class AdminRefundRequestListView(APIView):
    permission_classes = [IsAdminUser]
    pagination_class = AdminPagination

    def get(self, request):
        refund_items = OrderItem.objects.filter(
            status=OrderItem.Status.CANCELLED,
            order__payment_method=Order.PaymentMethod.PREPAID,
            order__payment_status=Order.PaymentStatus.PAID,
        ).select_related(
            "order",
            "order__user",
            "variant",
        )

        # Search.
        search = request.query_params.get("search", "").strip()

        if search:
            refund_items = refund_items.filter(
                Q(order__order_number__icontains=search)
                | Q(order__full_name__icontains=search)
                | Q(order__phone__icontains=search)
                | Q(order__user__username__icontains=search)
                | Q(order__user__email__icontains=search)
                | Q(product_title__icontains=search)
                | Q(refund_upi_id__icontains=search)
            )

        refund_items = refund_items.order_by(
            "-cancelled_at",
            "-id",
        )

        # Pagination.
        paginator = self.pagination_class()

        page = paginator.paginate_queryset(
            refund_items,
            request,
            view=self,
        )

        serializer = AdminOrderItemRequestSerializer(
            page,
            many=True,
            context={"request": request},
        )

        return api_response(
            "Refund requests fetched successfully.",
            {
                "count": paginator.page.paginator.count,
                "page_size": paginator.page.paginator.per_page,
                "next": paginator.get_next_link(),
                "previous": paginator.get_previous_link(),
                "results": serializer.data,
            },
        )
