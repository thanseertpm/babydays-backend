from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, Max, Min, Q
from django.shortcuts import get_object_or_404

from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import JSONParser, FormParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    Banner,
    Category,
    Product,
    ProductMedia,
    ProductVariant,
    Shop,
)

from user.models import ProductReview
from .serializers import (
    BannerSerializer,
    CategorySerializer,
    ProductSerializer,
    ProductVariantSerializer,
    TestimonialSerializer,
)

from administration.serializers import ShopSerializer

User = get_user_model()


def api_response(message, data=None, http_status=status.HTTP_200_OK, success=True):
    return Response(
        {
            "success": success,
            "message": message,
            "data": data,
        },
        status=http_status,
    )


def validation_error(message, errors=None):
    return Response(
        {
            "success": False,
            "message": message,
            "data": errors,
        },
        status=status.HTTP_400_BAD_REQUEST,
    )


class ProductPagination(PageNumberPagination):
    page_size = 15
    page_size_query_param = "page_size"
    max_page_size = 100


# ---------------- PUBLIC CATALOG ----------------


class CategoryListView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        categories = Category.objects.all()
        data = CategorySerializer(
            categories, many=True, context={"request": request}
        ).data
        return api_response("Categories fetched successfully.", data)


class ProductListView(APIView):
    permission_classes = [AllowAny]
    pagination_class = ProductPagination

    SORT_OPTIONS = {
        "price-low": ("min_variant_price", "id"),
        "price-high": ("-min_variant_price", "-id"),
        "newest": ("-created_at", "-id"),
        "rating": ("-rating_average", "-id"),
    }

    def get(self, request):
        products = (
            Product.objects.filter(is_active=True)
            .select_related("category")
            .prefetch_related(
                "images",
                "variants",
                "reviews__user",
            )
            .annotate(
                rating_average=Avg("reviews__rating"),
                review_count=Count("reviews", distinct=True),
                min_variant_price=Min(
                    "variants__price",
                    filter=Q(variants__is_available=True),
                ),
            )
        )

        # --------------------------------------------------
        # FILTER OPTIONS
        # --------------------------------------------------

        categories = list(
            Category.objects.order_by("title").values("id", "title", "slug")
        )

        brands = list(
            Product.objects.filter(is_active=True)
            .exclude(brand__isnull=True)
            .exclude(brand__exact="")
            .values_list("brand", flat=True)
            .distinct()
            .order_by("brand")
        )
        price_max = (
            ProductVariant.objects.filter(
                product__is_active=True,
                is_available=True,
            ).aggregate(max_price=Max("price"))["max_price"]
            or 100000
        )

        # --------------------------------------------------
        # SEARCH
        # --------------------------------------------------

        search = request.query_params.get("search", "").strip()

        if search:
            for term in search.split():
                products = products.filter(
                    Q(title__icontains=term)
                    | Q(brand__icontains=term)
                    | Q(category__title__icontains=term)
                )

        # --------------------------------------------------
        # CATEGORY FILTER
        # --------------------------------------------------

        category_slugs = [
            value.strip()
            for value in request.query_params.get("category", "").split(",")
            if value.strip() and value.strip() != "all"
        ]

        if category_slugs:
            products = products.filter(category__slug__in=category_slugs)

        # --------------------------------------------------
        # BRAND FILTER
        # --------------------------------------------------

        selected_brands = [
            value.strip()
            for value in request.query_params.get("brand", "").split(",")
            if value.strip() and value.strip() != "all"
        ]

        if selected_brands:
            brand_filter = Q()

            for brand in selected_brands:
                brand_filter |= Q(brand__iexact=brand)

            products = products.filter(brand_filter)

        # --------------------------------------------------
        # PRICE FILTER
        # --------------------------------------------------

        min_price = request.query_params.get("min_price", "").strip()

        max_price = request.query_params.get("max_price", "").strip()

        price_filter = {
            "variants__is_available": True,
        }

        if min_price:
            try:
                min_price = float(min_price)

                if min_price < 0:
                    raise ValueError

                price_filter["variants__price__gte"] = min_price

            except ValueError:
                return validation_error(
                    "Invalid minimum price.",
                    {"min_price": ["Enter a valid non-negative number."]},
                )

        if max_price:
            try:
                max_price = float(max_price)

                if max_price < 0:
                    raise ValueError

                price_filter["variants__price__lte"] = max_price

            except ValueError:
                return validation_error(
                    "Invalid maximum price.",
                    {"max_price": ["Enter a valid non-negative number."]},
                )

        if min_price and max_price and min_price > max_price:
            return validation_error(
                "Minimum price cannot be greater than maximum price.",
                {
                    "min_price": [
                        "Minimum price must be less than or equal to maximum price."
                    ]
                },
            )

        if min_price or max_price:
            products = products.filter(**price_filter).distinct()

        # --------------------------------------------------
        # IN-STOCK FILTER
        # --------------------------------------------------

        in_stock = request.query_params.get("in_stock", "").lower()

        if in_stock in ("true", "1", "yes"):
            products = products.filter(
                variants__is_available=True,
                variants__stock__gt=0,
            ).distinct()

        # --------------------------------------------------
        # NEW ARRIVALS FILTER
        # --------------------------------------------------

        new_arrivals = request.query_params.get("new_arrivals", "").lower()

        if new_arrivals in ("true", "1", "yes"):
            products = products.order_by("-created_at", "-id")

        # --------------------------------------------------
        # SORTING
        # --------------------------------------------------

        sort_by = request.query_params.get("sort", "newest").strip().lower()

        if sort_by not in self.SORT_OPTIONS:
            return validation_error(
                "Invalid sorting option.",
                {"sort": [f"Choose one of: {', '.join(self.SORT_OPTIONS.keys())}"]},
            )

        # Newest arrivals always remain newest-first.
        if new_arrivals in ("true", "1", "yes"):
            products = products.order_by("-created_at", "-id")
        else:
            products = products.order_by(*self.SORT_OPTIONS[sort_by])

        # --------------------------------------------------
        # PAGINATION
        # --------------------------------------------------

        paginator = self.pagination_class()

        page = paginator.paginate_queryset(
            products,
            request,
            view=self,
        )

        serializer = ProductSerializer(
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
                    "categories": categories,
                    "brands": brands,
                    "price_max": price_max,
                },
            },
        )


class ProductDetailView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, slug):
        product = get_object_or_404(
            Product.objects.select_related("category")
            .prefetch_related(
                "images",
                "variants",
                "reviews__user",
            )
            .annotate(
                rating_average=Avg("reviews__rating"),
                review_count=Count("reviews", distinct=True),
            ),
            slug=slug,
            is_active=True,
        )
        data = ProductSerializer(product, context={"request": request}).data
        return api_response("Product fetched successfully.", data)


class BannerListView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        banners = Banner.objects.filter(is_active=True).order_by(
            "display_order", "-created_at"
        )

        serializer = BannerSerializer(
            banners,
            many=True,
            context={"request": request},
        )

        return api_response(
            "Banners fetched successfully.",
            serializer.data,
        )


class ShopView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        shop = Shop.objects.filter(pk=1).first()

        if not shop:
            return api_response(
                "Shop information is not available.",
                None,
            )

        serializer = ShopSerializer(
            shop,
            context={"request": request},
        )

        return api_response(
            "Shop information retrieved successfully.",
            serializer.data,
        )


class TestimonialListView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        reviews = (
            ProductReview.objects.filter(rating__in=[4, 5])
            .select_related("user", "product")
            .order_by("-created_at")[:10]
        )

        serializer = TestimonialSerializer(
            reviews,
            many=True,
        )

        return api_response(
            "Testimonials fetched successfully.",
            serializer.data,
        )
