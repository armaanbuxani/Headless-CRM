from rest_framework.pagination import CursorPagination


class StandardCursorPagination(CursorPagination):
    """Default paging. Anchored to creation time, newest first."""

    page_size = 20
    page_size_query_param = 'limit'
    max_page_size = 200
    ordering = '-created_at'


class ActivityCursorPagination(StandardCursorPagination):
    """Timelines read in the order things happened, not the order they were
    typed — a call can be logged a day late, a meeting booked a week ahead."""

    ordering = '-occurred_at'
