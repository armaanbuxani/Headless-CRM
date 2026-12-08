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
    LeadEventStatus,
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
        indexes = [
            # For an owner's own uncontacted leads, newest first. The owner is
            # matched exactly so it comes first; the date is the sort so it comes
            # second, kept newest-first. Partial because almost every client has
            # been contacted — storing only the ones that have not keeps this to
            # the few thousand rows anyone actually queries, and a row leaves the
            # index as soon as someone makes contact.
            models.Index(
                fields=['owner', '-created_at'],
                condition=models.Q(uncontacted=True),
                name='client_owner_uncontacted_idx',
            ),
            # For every uncontacted lead agency-wide, newest first. Filed by date
            # alone, so the newest across everyone are simply the first entries —
            # the index above files by agent first, which means answering the same
            # question through it would mean visiting every agent and merging.
            models.Index(
                fields=['-created_at'],
                condition=models.Q(uncontacted=True),
                name='client_uncontacted_date_idx',
            ),
        ]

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
        indexes = [
            # For "the newest activities of one kind", the shape every timeline
            # and feed asks for. The kind is matched exactly, so it comes first;
            # the date is both filtered and sorted on, so it comes second, kept
            # newest-first so the rows are already in the order they're wanted.
            models.Index(
                fields=['type', '-occurred_at'],
                name='activity_type_date_idx',
            ),
        ]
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


class SourceAdapter(BaseModel):
    """How to read one third party's payload.

    The mapping is configuration, not code — a new lead source is a row in
    this table, never a deploy.
    """

    # Appears in the address the source posts to: /v1/ingest/<slug>
    slug = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=128)
    # Which country to assume for a number that arrives in local form.
    default_region = models.CharField(max_length=2, default='AE')
    # {"name": "enquirer.fullName", "phone": "enquirer.mobileNo"} — the key is
    # the field it lands in, the value is where to find it in the payload.
    # Empty is valid: an adapter is created first and filled in afterwards.
    mapping = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['slug']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # The slug is the address a source posts to, so it has one canonical
        # form. Lowercased here rather than at the serialiser so the admin
        # and the mapping helper cannot create an adapter that is unreachable.
        self.slug = self.slug.lower()
        return super().save(*args, **kwargs)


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
    status = models.CharField(
        max_length=16,
        choices=LeadEventStatus.choices,
        default=LeadEventStatus.RECEIVED,
    )
    error = models.TextField(blank=True, default='')
    # Derived from the source and the payload so a resend can be recognised.
    # Not unique — a repeat is stored and marked, never rejected.
    fingerprint = models.CharField(max_length=64, blank=True, default='')

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['source', 'fingerprint']),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=LeadEventStatus.values),
                name='lead_event_status_valid',
            ),
            # A parked lead is only useful if you can see why it parked.
            models.CheckConstraint(
                condition=(
                    ~models.Q(status=LeadEventStatus.FAILED)
                    | ~models.Q(error='')
                ),
                name='failed_lead_event_has_a_reason',
            ),
        ]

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
