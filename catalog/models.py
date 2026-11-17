import os
from django.db import models, transaction
from django.utils import timezone
from django.utils.text import slugify


def unique_slug(instance, value, queryset):
    base_slug = slugify(value) or "item"
    slug = base_slug
    number = 1

    while queryset.filter(slug=slug).exclude(pk=instance.pk).exists():
        slug = f"{base_slug}-{number}"
        number += 1

    return slug


class Category(models.Model):
    title = models.CharField(max_length=150)
    slug = models.SlugField(max_length=180, unique=True, blank=True)
    image = models.ImageField(
        upload_to="catalog/categories/",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["title"]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(self, self.title, Category.objects)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class Product(models.Model):
    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT,
        related_name="products",
    )
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True, blank=True)
    brand = models.CharField(max_length=120, blank=True, null=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = unique_slug(self, self.title, Product.objects)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class ProductMedia(models.Model):
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="images",
    )
    file = models.FileField(upload_to="catalog/products/")
    is_available = models.BooleanField(default=True)
    is_main = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    IMAGE_EXTENSIONS = {
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".webp",
        ".bmp",
        ".avif",
        ".tif",
        ".tiff",
    }

    def is_image_file(self):
        if not self.file:
            return False

        extension = os.path.splitext(self.file.name)[1].lower()
        return extension in self.IMAGE_EXTENSIONS

    def save(self, *args, **kwargs):
        with transaction.atomic():
            media = type(self).objects.filter(product_id=self.product_id)

            # Videos and other non-image files cannot be main.
            if not self.is_image_file():
                self.is_main = False

            elif not self.pk:
                # The first image becomes main, even if videos
                # were uploaded before it.
                has_main_image = any(
                    item.is_main and item.is_image_file() for item in media
                )

                if not has_main_image:
                    self.is_main = True

            # Only one file can be main for a product.
            if self.is_main:
                media.exclude(pk=self.pk).filter(is_main=True).update(
                    is_main=False,
                    updated_at=timezone.now(),
                )

            super().save(*args, **kwargs)

    def __str__(self):
        return f"Media for {self.product.title}"


class ProductVariant(models.Model):
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="variants",
    )
    image = models.ImageField(
        upload_to="catalog/variants/",
        blank=True,
        null=True,
    )
    type = models.CharField(max_length=80)
    value = models.CharField(max_length=120)
    mrp = models.DecimalField(max_digits=10, decimal_places=2)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    stock = models.PositiveIntegerField(default=0)
    is_available = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.product.title} - {self.value}"


class Banner(models.Model):
    caption = models.CharField(max_length=150, blank=True)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)

    cta_text = models.CharField(
        max_length=100,
        default="Shop Now",
    )
    cta_url = models.CharField(max_length=500)

    image = models.ImageField(
        upload_to="catalog/banners/",
    )

    is_active = models.BooleanField(default=True)
    display_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_order", "-created_at"]
        verbose_name = "Banner"
        verbose_name_plural = "Banners"

    def __str__(self):
        return self.title


class Shop(models.Model):
    WEEK_DAYS = [
        ("monday", "Monday"),
        ("tuesday", "Tuesday"),
        ("wednesday", "Wednesday"),
        ("thursday", "Thursday"),
        ("friday", "Friday"),
        ("saturday", "Saturday"),
        ("sunday", "Sunday"),
    ]

    name = models.CharField(max_length=255)
    logo = models.ImageField(upload_to="catalog/shop/", blank=True, null=True)
    email = models.EmailField()
    phone = models.CharField(max_length=20)

    visit_from = models.CharField(max_length=20, default="monday")
    visit_to = models.CharField(max_length=20, default="saturday")

    visit_time_start = models.TimeField(blank=True, null=True)
    visit_time_end = models.TimeField(blank=True, null=True)

    location = models.TextField()
    direction_link = models.URLField(max_length=1000, blank=True)

    instagram = models.URLField(max_length=500, blank=True)
    facebook = models.URLField(max_length=500, blank=True)
    youtube = models.URLField(max_length=500, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Shop Information"
        verbose_name_plural = "Shop Information"

    def __str__(self):
        return self.name