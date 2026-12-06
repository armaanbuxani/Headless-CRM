from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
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
from crm.services.ingest import ReplayRefused, ingest, replay_lead_event
from crm.services.suggest import (
    NotASample,
    RateLimited,
    SampleTooLarge,
    SuggestionUnavailable,
    suggest_mapping,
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

    @extend_schema(
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT, 503: OpenApiTypes.OBJECT},
        description=(
            'Paste one sample payload and get a proposed mapping back. Every '
            'path the model suggests is checked against that sample first, so '
            'a rule that does not resolve is reported rather than returned. '
            'Nothing is saved — the mapping comes back ready to PATCH onto an '
            'adapter, which is a separate deliberate call.'
        ),
    )
    @action(detail=False, methods=['post'])
    def suggest(self, request):
        try:
            suggestion = suggest_mapping(request.data)
        except (SampleTooLarge, NotASample) as exc:
            raise ValidationError(str(exc)) from exc
        except RateLimited as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        except SuggestionUnavailable as exc:
            # One endpoint is unavailable. Everything else still works, which
            # is the whole reason the model is not on the lead path.
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response({
            'mapping': suggestion.mapping,
            'accepted': [rule._asdict() for rule in suggestion.accepted],
            'rejected': [rule._asdict() for rule in suggestion.rejected],
            'usage': suggestion.usage,
        })


class LeadEventViewSet(viewsets.ReadOnlyModelViewSet):
    """Read only. The raw payload is the record you replay from, so nothing
    in the API may alter it."""

    queryset = LeadEvent.objects.all()
    serializer_class = LeadEventSerializer
    filterset_fields = ('source', 'client')

    @extend_schema(
        request=None,
        responses={200: LeadEventSerializer},
        description=(
            'Re-run the adapter\'s current mapping over this stored payload. '
            'Correct a mapping that was wrong, replay, and the lead is right '
            'again without anybody re-entering it.'
        ),
    )
    @action(detail=True, methods=['post'])
    def replay(self, request, pk=None):
        try:
            event = replay_lead_event(self.get_object())
        except ReplayRefused as exc:
            # Refusing is an ordinary answer here, not a server fault: the
            # caller asked for something that would change nothing or change
            # the wrong thing.
            raise ValidationError(str(exc)) from exc

        return Response(self.get_serializer(event).data)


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
