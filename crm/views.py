from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from crm.constants import LeadEventStatus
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
from crm.permissions import CanDeliverLeads
from crm.serializers import (
    ActivitySerializer,
    ClientDetailSerializer,
    ClientSerializer,
    CustomFieldDefSerializer,
    CustomFieldValueSerializer,
    LeadEventSerializer,
    SourceAdapterSerializer,
)
from crm.services.ingest import ingest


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


@extend_schema(
    request=OpenApiTypes.OBJECT,
    responses={
        201: OpenApiTypes.OBJECT,
        202: OpenApiTypes.OBJECT,
        404: OpenApiTypes.OBJECT,
    },
    description=(
        'Deliver one lead. The payload is stored exactly as sent before any '
        'parsing is attempted, so a mapping that turns out to be wrong can '
        'be corrected and replayed rather than losing the lead.'
    ),
)
class IngestView(APIView):
    """The address a lead source posts to.

    An unknown slug is the one delivery deliberately allowed to fail: storing
    payloads for sources that do not exist would let anyone holding a key fill
    the table, and a loud 404 means the sender retries and somebody notices.
    """

    permission_classes = [CanDeliverLeads]

    def post(self, request, slug):
        adapter = get_object_or_404(SourceAdapter, slug=slug.lower())
        event = ingest(adapter, request.data)

        created = event.status == LeadEventStatus.PROCESSED

        return Response(
            {'lead_event': str(event.id), 'status': event.status},
            status=(
                status.HTTP_201_CREATED if created
                else status.HTTP_202_ACCEPTED
            ),
        )
