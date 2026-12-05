from django.db import models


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


# An activity written *about* something that happened can be corrected later.
# Anything sent to the customer, or recorded by the system itself, cannot —
# the timeline has to reflect what actually left the building.
EDITABLE_ACTIVITY_TYPES = frozenset({
    ActivityType.PHONE_CALL,
    ActivityType.MEETING,
    ActivityType.NOTE,
})


class CustomFieldType(models.TextChoices):
    """The shapes a user-defined field can take."""

    TEXT = 'TEXT', 'Text'
    NUMBER = 'NUMBER', 'Number'
    DATE = 'DATE', 'Date'
    DROPDOWN = 'DROPDOWN', 'Dropdown'


class ApiKeyScope(models.TextChoices):
    """What a key is allowed to do. READ is for the widget, WRITE for MCP."""

    READ = 'READ', 'Read only'
    WRITE = 'WRITE', 'Read and write'
