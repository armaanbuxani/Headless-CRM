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


class AgentCursorPagination(StandardCursorPagination):
    """A directory reads alphabetically.

    `-created_at` is both meaningless for a staff list and absent from Django's
    user model, and a name is not unique enough to anchor a cursor on. The
    username is unique, stable and already ordered the way the ids run.
    """

    ordering = 'username'
