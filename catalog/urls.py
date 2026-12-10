from django.urls import path

from .views import (
    CategoryListView,
    ProductListView,
    ProductDetailView,
    BannerListView,ShopView,TestimonialListView
)

urlpatterns = [
    path("shop/", ShopView.as_view(), name="public-shop"),
    path("categories/", CategoryListView.as_view(), name="categories-list"),
    path("products/", ProductListView.as_view(), name="products-list"),
    path(
        "products/<slug:slug>/",
        ProductDetailView.as_view(),
        name="public-product-detail",
    ),
    path("banners/", BannerListView.as_view(), name="banner-list"),
    path("testimonials/", TestimonialListView.as_view(), name="testimonials"),
]
