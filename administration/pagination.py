
from rest_framework.pagination import PageNumberPagination


class AdminPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = "page_size"
    max_page_size = 100


class AdminCategoryPagination(AdminPagination):
    page_size = 12
    page_size_query_param = None