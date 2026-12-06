"""Receiving one lead.

The order here is the whole point. The raw payload is saved first and commits
on its own, so that a failure anywhere after it parks the lead rather than
losing it — a mapping that turns out to be wrong in a month is replayed from
these rows, and there is nothing to replay from if a parsing error rolled the
payload back.

Creating the client, assigning it and writing its timeline are a second,
separate all-or-nothing block: a client with no timeline, or an assignment
pointing at a client that was never created, is worse than nothing.
"""

import hashlib
import json

from django.db import transaction
from django.utils import timezone

from crm.constants import ActivityType, CustomFieldType, LeadEventStatus
from crm.models import (
    Activity,
    Client,
    CustomFieldDef,
    CustomFieldValue,
    LeadEvent,
    SourceAdapter,
)
from crm.services.assignment import next_agent
from crm.services.mapping import apply_mapping
from crm.services.phones import normalise_phone

class ReplayRefused(ValueError):
    """A replay that would change nothing, or would change the wrong thing."""


def fingerprint(source, payload):
    """A stable short hash of one delivery.

    Canonicalised first — sorted keys, no incidental spacing — so the same
    lead sent again with its fields in a different order is still recognised
    as the same delivery rather than a new one.
    """
    canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(f'{source}\n{canonical}'.encode()).hexdigest()


def ingest(adapter, payload):
    """Take one delivery and turn it into a client. Returns the LeadEvent.

    Never raises for an ordinary failure: the lead is parked with a reason
    and the caller reports success, because the sender has done nothing wrong
    and retrying would not help.
    """
    event = LeadEvent.objects.create(
        source=adapter.slug,
        raw_payload=payload,
        fingerprint=fingerprint(adapter.slug, payload),
    )

    if _already_seen(event):
        return _finish(event, LeadEventStatus.DUPLICATE)

    try:
        mapped = apply_mapping(payload, adapter.mapping)
        fields = dict(mapped.fields)
        phone = _normalise_phone(fields, adapter.default_region)

        if not _is_contactable(fields, phone):
            return _park(event, _nothing_usable(mapped))

        with transaction.atomic():
            agent = next_agent()
            client = _create_client(adapter, fields, mapped.custom_fields, agent)
    except Exception as exc:
        return _park(event, _reason(exc))

    return _finish(
        event,
        LeadEventStatus.PROCESSED,
        client=client,
        note='; '.join(
            _phone_note(phone, adapter.default_region)
            + _unresolved_note(mapped)
        ),
    )


def _already_seen(event):
    return (
        LeadEvent.objects
        .filter(source=event.source, fingerprint=event.fingerprint)
        .exclude(pk=event.pk)
        .exists()
    )


def _normalise_phone(fields, region):
    """Rewrite the phone in place and hand back what happened."""
    raw = fields.get('phone')
    if not raw:
        return None

    result = normalise_phone(raw, region)
    fields['phone'] = result.value
    return result


def _is_contactable(fields, phone):
    """A name, an email, or a number somebody could actually ring.

    "call me" survives in the phone field by design — an agent can read it
    and work it out. But it is not a way to reach anyone, so a lead carrying
    nothing else is parked rather than created and forgotten.
    """
    if fields.get('name') or fields.get('email'):
        return True

    return phone is not None and phone.normalised


def _phone_note(phone, region):
    """A number that arrived and could not be read is worth a note. An absent
    one is not — normalise_phone reports failure for that too, and without
    this guard every lead without a phone would look like a junk source.
    """
    if phone is not None and phone.value and not phone.normalised:
        return [f'phone "{phone.value}" is not a valid number for {region}']

    return []


def _unresolved_note(mapped):
    if not mapped.unresolved:
        return []
    return [f'no value found for {", ".join(sorted(mapped.unresolved))}']


def _nothing_usable(mapped):
    note = 'No name, phone or email could be read from this payload'
    if mapped.unresolved:
        note += f' (nothing found for {", ".join(sorted(mapped.unresolved))})'
    return note


def _reason(exc):
    """Never empty.

    A parked lead with no explanation is refused by the database, and plenty
    of exceptions carry no message of their own.
    """
    return str(exc).strip() or exc.__class__.__name__


def _create_client(adapter, fields, custom_fields, agent):
    client = Client.objects.create(
        source=adapter.slug,
        uncontacted=True,
        owner=agent,
        **fields,
    )

    _write_custom_fields(client, custom_fields)

    now = timezone.now()

    # performed_by stays empty on both: the system did this, and claiming
    # otherwise would poison the field that records who made a call.
    Activity.objects.create(
        client=client,
        type=ActivityType.STATUS_CHANGE,
        title=f'Lead received from {adapter.name}',
        occurred_at=now,
    )

    if agent is not None:
        Activity.objects.create(
            client=client,
            type=ActivityType.ASSIGNMENT,
            title=f'Assigned to {agent.get_full_name() or agent.get_username()}',
            occurred_at=now,
        )

    return client


def _write_custom_fields(client, custom_fields):
    """Definitions are created on demand rather than dropped: losing a value
    because nobody had defined a field for it is the thing this phase exists
    to prevent. Values are updated in place so a replay does not collide with
    the one value per client per field rule.
    """
    for name, value in custom_fields.items():
        definition, _ = CustomFieldDef.objects.get_or_create(
            name=name,
            defaults={'type': CustomFieldType.TEXT},
        )
        CustomFieldValue.objects.update_or_create(
            client=client,
            field=definition,
            defaults={'value': value},
        )


def replay_lead_event(event):
    """Re-run the *current* mapping over a payload already held.

    This is what saving the raw payload before parsing it was for. A mapping
    that pointed at the wrong field for a week is corrected once, and every
    stored delivery is run through it again.

    Unlike ingest, the whole thing is one transaction: the stored payload is
    already committed and in no danger, so there is nothing to protect it
    from. A replay either applies completely or changes nothing at all.
    """
    if event.status == LeadEventStatus.DUPLICATE:
        _refuse(
            event,
            'A repeat delivery cannot be replayed — the original holds the '
            'client, so replaying this one would create a second.',
        )

    adapter = SourceAdapter.objects.filter(slug=event.source).first()
    if adapter is None:
        _refuse(event, f'No adapter named "{event.source}" exists any more.')

    try:
        mapped = apply_mapping(event.raw_payload, adapter.mapping)
    except Exception as exc:
        _refuse(event, _reason(exc))

    fields = dict(mapped.fields)
    phone = _normalise_phone(fields, adapter.default_region)

    # The client and its history stay exactly as they were. A replay that
    # cannot produce a usable lead is a no-op, not a demolition.
    if event.client is None:
        # Creating: the lead has to be worth creating in the first place.
        if not _is_contactable(fields, phone):
            _refuse(event, _nothing_usable(mapped))
    elif not fields and not mapped.custom_fields:
        # Updating: this client has already proved it is worth having. The
        # only thing left to refuse is a mapping that produces nothing at all
        # — a notes-only correction is perfectly legitimate.
        _refuse(event, 'The current mapping produces nothing from this payload.')

    note = '; '.join(
        _phone_note(phone, adapter.default_region) + _unresolved_note(mapped)
    )

    with transaction.atomic():
        if event.client is None:
            agent = next_agent()
            client = _create_client(adapter, fields, mapped.custom_fields, agent)
        else:
            client = _remap_client(adapter, event.client, fields, mapped.custom_fields)

        return _finish(event, LeadEventStatus.PROCESSED, client=client, note=note)


def _refuse(event, reason):
    """Record why, and change nothing else.

    Replaying two hundred leads and finding thirty refused is only useful if
    the reasons are in the table rather than scattered across two hundred HTTP
    responses. The cost is that "a refused replay changes nothing" becomes
    "changes nothing except a note saying why".
    """
    event.error = reason
    event.save(update_fields=['error', 'updated_at'])
    raise ReplayRefused(reason)


def _remap_client(adapter, client, fields, custom_fields):
    """Overwrite what the mapping produces and nothing else.

    The owner, uncontacted and anything else an agent has touched are left
    alone — a replay must not reassign a lead Priya has already called, or
    mark it uncontacted again. A field the mapping no longer resolves keeps
    whatever it had rather than being blanked.
    """
    for name, value in fields.items():
        setattr(client, name, value)
    client.save(update_fields=[*fields, 'updated_at'])

    _write_custom_fields(client, custom_fields)

    Activity.objects.create(
        client=client,
        type=ActivityType.REPLAY,
        title=f'Re-mapped from the stored {adapter.name} payload',
        occurred_at=timezone.now(),
    )

    return client


def _park(event, reason):
    return _finish(event, LeadEventStatus.FAILED, note=reason)


def _finish(event, status, client=None, note=''):
    event.status = status
    event.client = client
    event.error = note
    event.save(update_fields=['status', 'client', 'error', 'updated_at'])
    return event
