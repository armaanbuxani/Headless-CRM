from django.contrib.auth.models import User
from django.db.models import Q
from django_filters import rest_framework as filters

from crm.models import Activity, Client


class ActivityFilter(filters.FilterSet):
    """Query parameters for /v1/activities — type, actor, client, date range."""

    occurred_after = filters.DateTimeFilter(
        field_name='occurred_at',
        lookup_expr='gte',
    )
    occurred_before = filters.DateTimeFilter(
        field_name='occurred_at',
        lookup_expr='lte',
    )
    title = filters.CharFilter(lookup_expr='icontains')

    class Meta:
        model = Activity
        fields = ('type', 'client', 'performed_by')


class ClientFilter(filters.FilterSet):
    """Query parameters for /v1/clients."""

    name = filters.CharFilter(lookup_expr='icontains')
    created_after = filters.DateTimeFilter(
        field_name='created_at',
        lookup_expr='gte',
    )
    created_before = filters.DateTimeFilter(
        field_name='created_at',
        lookup_expr='lte',
    )

    class Meta:
        model = Client
        fields = ('uncontacted', 'source', 'owner')


class AgentFilter(filters.FilterSet):
    """Query parameters for /v1/agents.

    `icontains` across the name fields, which is the query Q5 was cut for —
    there it was an unindexed scan of a million clients, here it is 250 rows.
    The same shape is right at one size and wrong at the other.

    Usernames are deliberately not searched. They are not returned either, so
    a caller has no way to understand why `?name=agent` would match the whole
    agency — every seeded username begins with it.
    """

    name = filters.CharFilter(method='filter_name')

    class Meta:
        model = User
        fields = ()

    def filter_name(self, queryset, name, value):
        return queryset.filter(
            Q(first_name__icontains=value) | Q(last_name__icontains=value)
        )
