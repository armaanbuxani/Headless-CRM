import hashlib
import secrets
import uuid

from django.conf import settings
from django.db import models

from crm.constants import (
    EDITABLE_ACTIVITY_TYPES,
    ActivityType,
    ApiKeyScope,
    CustomFieldType,
)


class BaseModel(models.Model):
    """Shared columns for every table: a random id and timestamps."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Client(BaseModel):
    """A person who enquired. A lead is simply a Client with uncontacted=True."""

    name = models.CharField(max_length=255)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    source = models.CharField(max_length=64, blank=True)
    notes = models.TextField(blank=True)
    uncontacted = models.BooleanField(default=True)
    follow_up_at = models.DateTimeField(null=True, blank=True)
    last_activity_at = models.DateTimeField(null=True, blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='clients',
    )

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name


class Activity(BaseModel):
    """One thing that happened to a client. Together they form the timeline."""

    client = models.ForeignKey(
        Client,
        on_delete=models.CASCADE,
        related_name='activities',
    )
    type = models.CharField(max_length=32, choices=ActivityType.choices)
    title = models.CharField(max_length=255, blank=True)
    body = models.TextField(blank=True)
    occurred_at = models.DateTimeField()
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='activities',
    )

    class Meta:
        ordering = ['-occurred_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(type__in=ActivityType.values),
                name='activity_type_valid',
            ),
        ]

    def __str__(self):
        return f'{self.get_type_display()} — {self.client_id}'

    @property
    def editable(self):
        """Derived from the type, never stored, so the two cannot disagree."""
        return self.type in EDITABLE_ACTIVITY_TYPES


class LeadEvent(BaseModel):
    """An inbound payload stored verbatim, before any parsing is attempted."""

    source = models.CharField(max_length=64)
    raw_payload = models.JSONField()
    client = models.ForeignKey(
        Client,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='lead_events',
    )

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.source} @ {self.created_at:%Y-%m-%d %H:%M}'


class CustomFieldDef(BaseModel):
    """A field this agency wanted that the canonical Client does not have."""

    name = models.CharField(max_length=128, unique=True)
    type = models.CharField(max_length=16, choices=CustomFieldType.choices)
    prefix = models.CharField(max_length=16, blank=True)
    suffix = models.CharField(max_length=16, blank=True)
    options = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(type__in=CustomFieldType.values),
                name='custom_field_type_valid',
            ),
        ]

    def __str__(self):
        return self.name


class CustomFieldValue(BaseModel):
    """One client's answer for one custom field."""

    client = models.ForeignKey(
        Client,
        on_delete=models.CASCADE,
        related_name='custom_field_values',
    )
    field = models.ForeignKey(
        CustomFieldDef,
        on_delete=models.CASCADE,
        related_name='values',
    )
    value = models.JSONField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['client', 'field'],
                name='one_value_per_client_field',
            ),
        ]

    def __str__(self):
        return f'{self.field_id} = {self.value}'


class ApiKey(BaseModel):
    """Permission for something to call the API. The plaintext is never stored."""

    name = models.CharField(max_length=128)
    scope = models.CharField(
        max_length=8,
        choices=ApiKeyScope.choices,
        default=ApiKeyScope.READ,
    )
    key_prefix = models.CharField(max_length=8)
    key_hash = models.CharField(max_length=64, unique=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(scope__in=ApiKeyScope.values),
                name='api_key_scope_valid',
            ),
        ]

    def __str__(self):
        return f'{self.name} ({self.key_prefix}…)'

    @staticmethod
    def hash_key(raw_key):
        return hashlib.sha256(raw_key.encode()).hexdigest()

    @classmethod
    def issue(cls, name, scope=ApiKeyScope.READ):
        """Create a key and return (instance, plaintext). Shown once, never again."""
        raw_key = secrets.token_urlsafe(32)
        instance = cls.objects.create(
            name=name,
            scope=scope,
            key_prefix=raw_key[:8],
            key_hash=cls.hash_key(raw_key),
        )
        return instance, raw_key

    @property
    def is_active(self):
        return self.revoked_at is None
