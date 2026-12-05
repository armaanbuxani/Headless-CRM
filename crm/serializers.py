from rest_framework import serializers

from crm.models import (
    Activity,
    Client,
    CustomFieldDef,
    CustomFieldValue,
    LeadEvent,
)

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


class ClientSerializer(serializers.ModelSerializer):
    """Flat representation, used for lists and writes."""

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
            'created_at',
            'updated_at',
        )
        read_only_fields = READ_ONLY


class ClientDetailSerializer(ClientSerializer):
    """Adds the timeline. Detail only — a list of these would be enormous."""

    activities = ActivitySerializer(many=True, read_only=True)

    class Meta(ClientSerializer.Meta):
        fields = ClientSerializer.Meta.fields + ('activities',)


class LeadEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = LeadEvent
        fields = (
            'id',
            'source',
            'raw_payload',
            'client',
            'created_at',
            'updated_at',
        )
        read_only_fields = READ_ONLY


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
