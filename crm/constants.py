from django.db import models

# Canonical Client fields an adapter may write to. uncontacted is always true
# for a new lead, owner is decided by round-robin and source comes from the
# adapter slug — none of the three are a stranger's to set.
MAPPABLE_CLIENT_FIELDS = frozenset({'name', 'email', 'phone', 'notes'})

# Anything else an adapter wants to keep: "custom:Property Reference".
CUSTOM_FIELD_PREFIX = 'custom:'

# Leads are shared between the members of this Django group — a group rather
# than every active user, so the admin account never gets handed a lead.
AGENTS_GROUP_NAME = 'Agents'

# Where a number arriving without a country code is assumed to be from.
DEFAULT_PHONE_REGION = 'AE'

# How much of a client's timeline comes back embedded in the client itself,
# and the most a caller may ask for. A nested collection cannot be paged, so
# it has to be bounded: the busiest client in the seeded database has 4,992
# activities, which made one record 1,586 KB. The whole timeline is at
# /v1/activities?client=.
DEFAULT_EMBEDDED_ACTIVITIES = 20
MAX_EMBEDDED_ACTIVITIES = 100

# How far back /v1/stats looks when the caller does not name a window. The
# resolved window is echoed in every response, so a default is never silent.
STATS_DEFAULT_WINDOW_DAYS = 7

# A sample payload is one lead, not a database export. The limit exists so a
# careless paste cannot turn into a bill.
MAX_SAMPLE_PAYLOAD_BYTES = 64 * 1024


class ActivityType(models.TextChoices):
    """Every kind of entry that can appear on a client's timeline."""

    PHONE_CALL = 'PHONE_CALL', 'Phone call'
    MESSAGE = 'MESSAGE', 'Message'
    MEETING = 'MEETING', 'Meeting'
    NOTE = 'NOTE', 'Note'
    CONTENT_MESSAGE = 'CONTENT_MESSAGE', 'Content message'
    CONTENT_FILE = 'CONTENT_FILE', 'Content file'
    CONTENT_PAGE = 'CONTENT_PAGE', 'Content page'
    STATUS_CHANGE = 'STATUS_CHANGE', 'Status change'
    ASSIGNMENT = 'ASSIGNMENT', 'Assignment'
    REPLAY = 'REPLAY', 'Re-mapped from the stored payload'


# An activity written *about* something that happened can be corrected later.
# Anything sent to the customer, or recorded by the system itself, cannot —
# the timeline has to reflect what actually left the building.
EDITABLE_ACTIVITY_TYPES = frozenset({
    ActivityType.PHONE_CALL,
    ActivityType.MEETING,
    ActivityType.NOTE,
})


class LeadEventStatus(models.TextChoices):
    """How far a stored payload got.

    DUPLICATE exists only because repeat deliveries are kept rather than
    dropped — without it they would sit as RECEIVED forever and look like a
    backlog of unprocessed leads.
    """

    RECEIVED = 'RECEIVED', 'Received'
    PROCESSED = 'PROCESSED', 'Processed'
    FAILED = 'FAILED', 'Failed'
    DUPLICATE = 'DUPLICATE', 'Duplicate'


class CustomFieldType(models.TextChoices):
    """The shapes a user-defined field can take."""

    TEXT = 'TEXT', 'Text'
    NUMBER = 'NUMBER', 'Number'
    DATE = 'DATE', 'Date'
    DROPDOWN = 'DROPDOWN', 'Dropdown'


class ApiKeyScope(models.TextChoices):
    """What a key is allowed to do.

    READ is for the widget, WRITE for MCP. INGEST is for a third party that
    may deliver leads and nothing else — that key lives inside their system,
    pasted in by someone we don't employ, so it carries as little authority
    as it possibly can.
    """

    READ = 'READ', 'Read only'
    WRITE = 'WRITE', 'Read and write'
    INGEST = 'INGEST', 'Deliver leads only'
