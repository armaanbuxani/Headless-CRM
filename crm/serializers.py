from django.contrib.auth.models import User
from rest_framework import serializers
from rest_framework.validators import UniqueValidator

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
    """Adds the timeline. Detail only — a list of these would be enormous."""

    activities = ActivitySerializer(many=True, read_only=True)

    class Meta(ClientSerializer.Meta):
        fields = ClientSerializer.Meta.fields + ('activities',)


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
