from django.contrib.auth.models import User
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

from crm.constants import (
    DEFAULT_EMBEDDED_ACTIVITIES,
    SYSTEM_ACTIVITY_TYPES,
    ActivityType,
)
from crm.models import (
    Activity,
    Client,
    CustomFieldDef,
    CustomFieldValue,
    LeadEvent,
    SourceAdapter,
)
from crm.services.mapping import MappingError, check_mapping

# Set by the system on every model, never accepted from a caller.
READ_ONLY = ('id', 'created_at', 'updated_at')


class ActivitySerializer(serializers.ModelSerializer):
    # Not a column — derived from the type. Exposed so a caller can tell
    # whether a PATCH will be allowed without having to attempt one.
    editable = serializers.BooleanField(read_only=True)

    def validate_type(self, value):
        """The system's own entries are not a caller's to write.

        An assignment is the evidence that round-robin ran; a status change is
        the evidence a lead arrived or stopped being one. Any key with WRITE
        scope could otherwise forge them, and forgeable evidence is not
        evidence. The system writes its own through the model, which is the
        whole distinction.
        """
        # Creation only. A PUT against an existing assignment restates its
        # type, and refusing that here would answer "cannot be created" to
        # somebody who is editing — the editability rule already refuses it,
        # with the reason that actually applies.
        if self.instance is None and value in SYSTEM_ACTIVITY_TYPES:
            raise serializers.ValidationError(
                f'{ActivityType(value).label} entries are written by the CRM '
                f'itself and cannot be created through the API.'
            )

        # An entry's kind is what happened. Title and body are corrections;
        # turning a note into a phone call is rewriting history — and it would
        # leave a contacted client still flagged as a lead, because the flag
        # is settled when the entry is written.
        if self.instance is not None and value != self.instance.type:
            raise serializers.ValidationError(
                'An activity\'s type cannot be changed after it is recorded. '
                'Correct the title or body, or record what actually happened '
                'as a new entry.'
            )

        return value

    class Meta:
        model = Activity
        fields = (
            'id',
            'client',
            'type',
            'title',
            'body',
            'occurred_at',
            'performed_by',
            'editable',
            'created_at',
            'updated_at',
        )
        read_only_fields = READ_ONLY


def _display_name(user):
    """What to call an agent. Falls back to the username rather than to ''."""
    return user.get_full_name() or user.username


class AgentSerializer(serializers.ModelSerializer):
    """An agent, by id and name.

    Email is deliberately absent. Resolving a name to an id is all the MCP
    server needs, nothing else in the API returns an agent's address, and a
    field added later is backwards-compatible in a way that one removed is not.
    """

    name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ('id', 'name')

    def get_name(self, user) -> str:
        return _display_name(user)


class ClientSerializer(serializers.ModelSerializer):
    """Flat representation, used for lists and writes."""

    # Denormalised for readers only: `owner` still means the id, so writes and
    # filters are unchanged. Null for an unassigned client — the same call as
    # the widget drawing no chip for a lead that arrived with no source.
    owner_name = serializers.SerializerMethodField()

    class Meta:
        model = Client
        fields = (
            'id',
            'name',
            'email',
            'phone',
            'source',
            'notes',
            'uncontacted',
            'follow_up_at',
            'last_activity_at',
            'owner',
            'owner_name',
            'created_at',
            'updated_at',
        )
        read_only_fields = READ_ONLY

    def get_owner_name(self, client) -> str | None:
        owner = client.owner
        return _display_name(owner) if owner is not None else None


class ClientDetailSerializer(ClientSerializer):
    """Adds a bounded slice of the timeline, newest first.

    Bounded because a collection nested inside a record cannot be paged. The
    busiest client in the seeded database has 4,992 activities, and returning
    all of them made a single response 1,586 KB — fine for a database client,
    impossible for anything with a context window. The whole timeline lives at
    /v1/activities?client=, which is ordered, filterable and paged.
    """

    activities = serializers.SerializerMethodField()
    activity_count = serializers.SerializerMethodField()

    class Meta(ClientSerializer.Meta):
        fields = ClientSerializer.Meta.fields + ('activities', 'activity_count')

    @extend_schema_field(ActivitySerializer(many=True))
    def get_activities(self, client):
        limit = self.context.get('activity_limit', DEFAULT_EMBEDDED_ACTIVITIES)

        # Ordered here rather than leaning on Meta.ordering: a slice of an
        # unordered queryset is an arbitrary twenty rows that look correct.
        # The slice is on the queryset, so the LIMIT reaches Postgres instead
        # of fetching five thousand rows and discarding most of them.
        timeline = client.activities.order_by('-occurred_at')[:limit]

        return ActivitySerializer(timeline, many=True).data

    def get_activity_count(self, client) -> int:
        """The real total, so a caller knows what the slice left out.

        Cheap only because this is one client behind the foreign-key index —
        Phase 3 measured the 4,992-activity whale at 0.42 ms. The list
        endpoints cannot do this without counting a million rows, which is
        why they page by cursor and report no total at all.
        """
        return client.activities.count()


class SourceAdapterSerializer(serializers.ModelSerializer):
    class Meta:
        model = SourceAdapter
        fields = (
            'id',
            'slug',
            'name',
            'default_region',
            'mapping',
            'created_at',
            'updated_at',
        )
        read_only_fields = READ_ONLY
        # Slugs are lowercased on save, so uniqueness has to be checked the
        # same way — otherwise "Bayut" passes validation and then collides
        # with "bayut" at the database.
        extra_kwargs = {
            'slug': {
                'validators': [
                    UniqueValidator(
                        queryset=SourceAdapter.objects.all(),
                        lookup='iexact',
                    ),
                ],
            },
        }

    def validate_mapping(self, value):
        """Shape, destinations and path syntax, all refused at save time.

        The rules live in the service layer; this only turns a refusal into
        a 400 so a typo never reaches a lead at three in the morning.
        """
        try:
            check_mapping(value)
        except MappingError as exc:
            raise serializers.ValidationError(str(exc)) from exc

        return value


class LeadEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = LeadEvent
        fields = (
            'id',
            'source',
            'raw_payload',
            'client',
            'status',
            'error',
            'fingerprint',
            'created_at',
            'updated_at',
        )
        # Written by ingest, never by a caller. The viewset is read-only
        # today; this keeps them read-only if a write path is ever added.
        read_only_fields = READ_ONLY + ('status', 'error', 'fingerprint')


class CustomFieldDefSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomFieldDef
        fields = (
            'id',
            'name',
            'type',
            'prefix',
            'suffix',
            'options',
            'created_at',
            'updated_at',
        )
        read_only_fields = READ_ONLY


class CustomFieldValueSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomFieldValue
        fields = (
            'id',
            'client',
            'field',
            'value',
            'created_at',
            'updated_at',
        )
        read_only_fields = READ_ONLY
