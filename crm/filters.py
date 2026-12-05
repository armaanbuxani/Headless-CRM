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
