from django.contrib.auth.models import User
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from crm.constants import (
    AGENTS_GROUP_NAME,
    DEFAULT_EMBEDDED_ACTIVITIES,
    MAX_EMBEDDED_ACTIVITIES,
    LeadEventStatus,
)
from crm.filters import ActivityFilter, AgentFilter, ClientFilter
from crm.models import (
    Activity,
    Client,
    CustomFieldDef,
    CustomFieldValue,
    LeadEvent,
    SourceAdapter,
)
from crm.pagination import ActivityCursorPagination, AgentCursorPagination
from crm.permissions import CanDeliverLeads
from crm.serializers import (
    ActivitySerializer,
    AgentSerializer,
    ClientDetailSerializer,
    ClientSerializer,
    CustomFieldDefSerializer,
    CustomFieldValueSerializer,
    LeadEventSerializer,
    SourceAdapterSerializer,
)
from crm.services.ingest import ReplayRefused, ingest, replay_lead_event
from crm.services.stats import collect_stats
from crm.services.timeline import record
from crm.services.suggest import (
    NotASample,
    RateLimited,
    SampleTooLarge,
    SuggestionUnavailable,
    suggest_mapping,
)


@extend_schema_view(
    retrieve=extend_schema(
        parameters=[
            OpenApiParameter(
                name='activities',
                type=OpenApiTypes.INT,
                description=(
                    'How many of the most recent timeline entries to embed. '
                    'Defaults to 20; a larger value is reduced to the maximum '
                    'rather than refused, and 0 returns the record alone. '
                    '`activity_count` always reports the real total, and the '
                    'whole timeline is at /v1/activities?client=.'
                ),
            ),
        ],
    ),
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
        # Every response carries owner_name, so the owner is joined rather
        # than fetched per row — otherwise a page of twenty clients costs
        # twenty extra queries and the cost grows with the page size.
        #
        # The timeline is deliberately not prefetched. Prefetching exists to
        # stop an N+1 across many parents; a detail response has one, and a
        # prefetched relation loads every activity before the slice can throw
        # them away — which is this fix looking finished without being it.
        return super().get_queryset().select_related('owner')

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['activity_limit'] = self.requested_activity_limit()
        return context

    def requested_activity_limit(self):
        """How much timeline the caller asked for, within what we will give.

        Clamped rather than refused, matching how pagination treats an
        oversized `limit` — an unreasonable number is a caller who wants
        plenty, not a caller who wants an error.
        """
        raw = self.request.query_params.get('activities')
        # An empty value is what a form sends for a field nobody filled in.
        # That is a caller who did not specify, not one who got it wrong.
        if raw is None or raw.strip() == '':
            return DEFAULT_EMBEDDED_ACTIVITIES

        try:
            requested = int(raw)
        except (TypeError, ValueError):
            raise ValidationError({'activities': 'Must be a whole number.'})

        return max(0, min(requested, MAX_EMBEDDED_ACTIVITIES))


class ActivityViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """The timeline. Append-only, so there is no destroy here.

    Composed from the mixins it should have rather than being a ModelViewSet
    that refuses one method: DELETE is then genuinely unsupported and answers
    405 on its own, instead of being supported and declined. Deleting the only
    call on a client used to leave them marked contacted with nothing on the
    record showing contact.
    """

    queryset = Activity.objects.all()
    serializer_class = ActivitySerializer
    filterset_class = ActivityFilter
    pagination_class = ActivityCursorPagination

    def perform_create(self, serializer):
        """Through the service, so the client keeps up with its own timeline.

        A call logged against a lead nobody had spoken to has to clear the
        flag, move `last_activity_at` and say on the timeline that it
        happened. None of that is the serializer's business.
        """
        fields = dict(serializer.validated_data)
        client = fields.pop('client')

        serializer.instance = record(client, **fields)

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


class AgentViewSet(viewsets.ReadOnlyModelViewSet):
    """The agent directory — who the owner ids belong to.

    Read-only on purpose. Agents are created by the seed and by admin, and a
    writable user endpoint would be reachable with an ordinary WRITE key,
    turning a CRM credential into an account-creation tool.

    Scoped to the Agents group for the same reason the group exists at all:
    the admin account is never handed a lead, and should not be listed as
    somebody who could be.
    """

    queryset = User.objects.filter(groups__name=AGENTS_GROUP_NAME)
    serializer_class = AgentSerializer
    filterset_class = AgentFilter
    pagination_class = AgentCursorPagination


class StatsView(APIView):
    """Counts rather than rows.

    Not a viewset: nothing here is retrievable by id, and there is no resource
    behind it. The counting itself lives in the service — this only reads the
    window off the query string and hands it over.
    """

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='since',
                type=OpenApiTypes.DATETIME,
                description=(
                    'Start of the window for arrival counts. Defaults to seven '
                    'days ago. The resolved value is echoed in the response; '
                    'uncontacted_now is current and ignores it.'
                ),
            ),
            OpenApiParameter(
                name='until',
                type=OpenApiTypes.DATETIME,
                description=(
                    'End of the window for arrival counts. Open-ended by '
                    'default. Use it to exclude leads that arrived too '
                    'recently to have been answered yet.'
                ),
            ),
        ],
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        return Response(collect_stats(
            self.moment('since'), self.moment('until')
        ))

    def moment(self, name):
        """One timestamp off the query string, or None if it was not given."""
        raw = self.request.query_params.get(name)
        if raw is None or raw.strip() == '':
            return None

        return serializers.DateTimeField().to_internal_value(raw)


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
