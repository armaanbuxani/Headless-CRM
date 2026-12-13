"""Recording what happened, and keeping the client consistent with it.

A client carries two summaries of their own timeline — whether anybody has
contacted them, and when anything last did. Both were written only by the
seeder, so the first call ever logged through the API left them disagreeing
with the history underneath: a lead with a viewing on record still sitting in
the uncontacted inbox. That is the inconsistency the seed was rebuilt to
remove, reached from the other end.

Nothing here is specific to the MCP server. Any client writing an activity
needs the client record to keep up with it.
"""

from django.db import transaction

from crm.constants import CONTACT_ACTIVITY_TYPES, ActivityType
from crm.models import Activity


@transaction.atomic
def record(client, **fields):
    """Write one entry to a client's timeline and bring the client with it.

    Atomic on purpose: a flag that flipped without the entry explaining it, or
    an entry without the flag, is worse than either change failing outright.
    """
    fields.setdefault('title', '')
    if not fields['title']:
        # A row with no title reads as a blank line on the timeline. The type
        # always has something sensible to say about itself.
        fields['title'] = ActivityType(fields['type']).label

    activity = Activity.objects.create(client=client, **fields)
    _bring_the_client_up_to_date(client, activity)

    return activity


def _bring_the_client_up_to_date(client, activity):
    """Move `last_activity_at`, and retire the lead if this was contact."""
    changed = []

    # The later of the two, not simply the newest write: logging a call from
    # last week is ordinary, and it must not drag the timestamp backwards.
    if client.last_activity_at is None or activity.occurred_at > client.last_activity_at:
        client.last_activity_at = activity.occurred_at
        changed.append('last_activity_at')

    if client.uncontacted and activity.type in CONTACT_ACTIVITY_TYPES:
        client.uncontacted = False
        changed.append('uncontacted')

        # Written straight through the model rather than back through this
        # function — it would recurse, and the serializer refuses system types
        # precisely so that only the system can say this about itself.
        Activity.objects.create(
            client=client,
            type=ActivityType.STATUS_CHANGE,
            title='Contacted — no longer a new lead',
            occurred_at=activity.occurred_at,
        )

    if changed:
        client.save(update_fields=[*changed, 'updated_at'])
