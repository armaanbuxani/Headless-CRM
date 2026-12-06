from rest_framework import viewsets
from rest_framework.exceptions import PermissionDenied

from crm.filters import ActivityFilter, ClientFilter
from crm.models import (
    Activity,
    Client,
    CustomFieldDef,
    CustomFieldValue,
    LeadEvent,
    SourceAdapter,
)
from crm.pagination import ActivityCursorPagination
from crm.serializers import (
    ActivitySerializer,
    ClientDetailSerializer,
    ClientSerializer,
    CustomFieldDefSerializer,
    CustomFieldValueSerializer,
    LeadEventSerializer,
    SourceAdapterSerializer,
)


class ClientViewSet(viewsets.ModelViewSet):
    queryset = Client.objects.all()
    serializer_class = ClientSerializer
    filterset_class = ClientFilter

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return ClientDetailSerializer
        return ClientSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action == 'retrieve':
            # The detail response nests the timeline. Prefetching keeps it at
            # two queries instead of one per activity.
            return queryset.prefetch_related('activities')
        return queryset


class ActivityViewSet(viewsets.ModelViewSet):
    queryset = Activity.objects.all()
    serializer_class = ActivitySerializer
    filterset_class = ActivityFilter
    pagination_class = ActivityCursorPagination

    def perform_update(self, serializer):
        """Refuse edits to anything the timeline treats as immutable.

        The rule lives on the model as Activity.editable, which reads the set
        in constants.py. This only decides the HTTP response: 403, because the
        request is understood and disallowed rather than malformed.
        """
        if not serializer.instance.editable:
            raise PermissionDenied(
                f'{serializer.instance.get_type_display()} activities cannot '
                f'be edited — the timeline records what was actually sent.'
            )
        serializer.save()


class SourceAdapterViewSet(viewsets.ModelViewSet):
    """Configuration, not data. One row per lead source."""

    queryset = SourceAdapter.objects.all()
    serializer_class = SourceAdapterSerializer
    # Addressed by slug rather than id: the slug is already the public handle
    # for a source, and it is what appears in the URL the source posts to.
    lookup_field = 'slug'


class LeadEventViewSet(viewsets.ReadOnlyModelViewSet):
    """Read only. The raw payload is the record you replay from, so nothing
    in the API may alter it."""

    queryset = LeadEvent.objects.all()
    serializer_class = LeadEventSerializer
    filterset_fields = ('source', 'client')


class CustomFieldDefViewSet(viewsets.ModelViewSet):
    queryset = CustomFieldDef.objects.all()
    serializer_class = CustomFieldDefSerializer
    filterset_fields = ('type',)


class CustomFieldValueViewSet(viewsets.ModelViewSet):
    queryset = CustomFieldValue.objects.all()
    serializer_class = CustomFieldValueSerializer
    filterset_fields = ('client', 'field')
