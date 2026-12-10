from rest_framework import serializers

from user.serializers import ProductReviewSerializer

from .models import (
    Banner,
    Category,
    Product,
    ProductMedia,
    ProductVariant,
)

from user.models import ProductReview


class CategorySerializer(serializers.ModelSerializer):
    image = serializers.ImageField(
        required=True,
        allow_null=False,
    )

    class Meta:
        model = Category
        fields = ["id", "title", "slug", "image", "created_at"]


class ProductMediaSerializer(serializers.ModelSerializer):
    file = serializers.SerializerMethodField()

    class Meta:
        model = ProductMedia
        fields = [
            "id",
            "file",
            "is_available",
            "is_main",
            "created_at",
            "updated_at",
        ]

    def get_file(self, obj):
        if not obj.file:
            return None

        request = self.context.get("request")
        url = obj.file.url
        return request.build_absolute_uri(url) if request else url


class ProductVariantSerializer(serializers.ModelSerializer):
    image = serializers.ImageField(
        required=False,
        allow_null=True,
    )

    class Meta:
        model = ProductVariant
        fields = [
            "id",
            "type",
            "value",
            "image",
            "mrp",
            "price",
            "stock",
            "is_available",
            "created_at",
            "updated_at",
        ]

    def get_image(self, obj):
        if not obj.image:
            return None

        request = self.context.get("request")
        image_url = obj.image.url

        return request.build_absolute_uri(image_url) if request else image_url


class ProductSerializer(serializers.ModelSerializer):
    category_detail = CategorySerializer(source="category", read_only=True)

    main_image = serializers.SerializerMethodField()
    files = ProductMediaSerializer(
        source="images",
        many=True,
        read_only=True,
    )

    variants = ProductVariantSerializer(many=True, read_only=True)
    reviews = ProductReviewSerializer(many=True, read_only=True)
    rating = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "id",
            "category",
            "category_detail",
            "title",
            "slug",
            "brand",
            "description",
            "is_active",
            "main_image",
            "files",
            "variants",
            "rating",
            "reviews",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "slug",
            "category_detail",
            "main_image",
            "files",
            "variants",
            "created_at",
            "updated_at",
        ]

    def get_main_image(self, obj):
        media_files = list(obj.images.all())

        # Prefer the explicitly selected main file.
        main_media = next(
            (
                item
                for item in media_files
                if item.is_available and item.is_main and item.file
            ),
            None,
        )

        # Fall back to the first available file.
        if not main_media:
            main_media = next(
                (item for item in media_files if item.is_available and item.file),
                None,
            )

        if not main_media:
            return None

        request = self.context.get("request")
        url = main_media.file.url

        return request.build_absolute_uri(url) if request else url

    def get_rating(self, obj):
        average = getattr(obj, "rating_average", None)

        return round(float(average), 1) if average is not None else 0


class BannerSerializer(serializers.ModelSerializer):
    image = serializers.SerializerMethodField()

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
            "display_order",
        ]

    def get_image(self, obj):
        if not obj.image:
            return None

        request = self.context.get("request")
        image_url = obj.image.url

        if request:
            return request.build_absolute_uri(image_url)

        return image_url


class TestimonialSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)
    product_title = serializers.CharField(
        source="product.title",
        read_only=True,
    )

    class Meta:
        model = ProductReview
        fields = [
            "id",
            "username",
            "product_title",
            "rating",
            "review",
            "created_at",
        ]