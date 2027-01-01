from rest_framework.filters import OrderingFilter
from rest_framework.pagination import PageNumberPagination


class OptionalPagination(PageNumberPagination):
    """
    Only paginates if the client provides a page size. Otherwise, a plain list with everything is returned.
    """
    page_size = None
    page_size_query_param = 'page_size'


class StableOrderingFilter(OrderingFilter):
    """
    Sorts by primary key (newest first) last. Without an unambiguous order, rows that are equal in all requested fields
    could show up on multiple pages, or not at all.
    """

    def get_ordering(self, request, queryset, view):
        return [*(super().get_ordering(request, queryset, view) or []), '-pk']
