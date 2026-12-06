from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import Group, User

from crm.constants import AGENTS_GROUP_NAME, ActivityType, LeadEventStatus
from crm.models import Activity, Client, CustomFieldValue, LeadEvent, SourceAdapter
from crm.tests.base import ApiTestCase
from crm.tests.test_activities import LOCKED_TYPES
from crm.tests.test_mapping import MAPPINGS, load_payload

# The mistake this whole sub-phase exists to undo: the phone instruction
# pointing at the property reference.
WRONG = {'name': 'enquirer.fullName', 'phone': 'propRef'}
RIGHT = MAPPINGS['bayut']


class ReplayTestCase(ApiTestCase):
    def setUp(self):
        self.adapter = SourceAdapter.objects.create(
            slug='bayut',
            name='Bayut',
            default_region='AE',
            mapping=WRONG,
        )
        group = Group.objects.create(name=AGENTS_GROUP_NAME)
        self.priya = User.objects.create_user('priya', first_name='Priya')
        # A second agent exists purely so that reassignment would be visible.
        # With one agent in the pool, "replay reassigns the owner" picks the
        # same person and no assertion can tell the difference.
        self.ahmed = User.objects.create_user('ahmed', first_name='Ahmed')
        group.user_set.add(self.priya, self.ahmed)
        self.as_write()

    def deliver(self, payload=None, slug='bayut'):
        response = self.client.post(
            f'{self.INGEST_URL}/{slug}',
            payload if payload is not None else load_payload('bayut'),
            format='json',
        )
        return LeadEvent.objects.get(id=response.json()['lead_event'])

    def remap(self, mapping):
        self.adapter.mapping = mapping
        self.adapter.save()

    def replay(self, event):
        return self.client.post(f'{self.LEAD_EVENTS_URL}/{event.id}/replay')


class WhatCanBeReplayedTests(ReplayTestCase):
    def test_a_processed_lead_replays(self):
        """The case the decision exists for — it succeeded, it was just wrong."""
        event = self.deliver()
        self.assertEqual(event.status, LeadEventStatus.PROCESSED)

        self.remap(RIGHT)

        self.assertEqual(self.replay(event).status_code, 200)

    def test_a_parked_lead_replays(self):
        self.remap({'name': 'nowhere.at.all'})
        event = self.deliver()
        self.assertEqual(event.status, LeadEventStatus.FAILED)

        self.remap(RIGHT)

        self.assertEqual(self.replay(event).status_code, 200)
        self.assertEqual(Client.objects.count(), 1)

    def test_a_stranded_received_row_replays(self):
        """The crash state from 2.4 — a row between the two commits. If
        replay refused it, splitting the transaction would buy nothing."""
        event = self.deliver()
        LeadEvent.objects.filter(pk=event.pk).update(
            status=LeadEventStatus.RECEIVED,
            client=None,
        )
        Client.objects.all().delete()
        event.refresh_from_db()

        self.remap(RIGHT)

        self.assertEqual(self.replay(event).status_code, 200)
        self.assertEqual(Client.objects.count(), 1)

    def test_a_duplicate_is_refused_and_nothing_moves(self):
        self.deliver()
        self.deliver()
        duplicate = LeadEvent.objects.get(status=LeadEventStatus.DUPLICATE)

        clients = Client.objects.count()
        activities = Activity.objects.count()
        self.remap(RIGHT)

        self.assertEqual(self.replay(duplicate).status_code, 400)
        self.assertEqual(Client.objects.count(), clients)
        self.assertEqual(Activity.objects.count(), activities)

    def test_an_unknown_lead_event_is_404(self):
        response = self.client.post(f'{self.LEAD_EVENTS_URL}/{uuid4()}/replay')
        self.assertEqual(response.status_code, 404)

    def test_a_deleted_adapter_is_refused_with_a_reason(self):
        """2.1 kept source a plain string so payloads outlive their
        configuration, which makes this reachable by design."""
        event = self.deliver()
        self.adapter.delete()

        response = self.replay(event)

        self.assertEqual(response.status_code, 400)
        self.assertIn('bayut', str(response.json()))


class UpdateInPlaceTests(ReplayTestCase):
    def test_the_same_client_is_corrected_not_duplicated(self):
        event = self.deliver()
        client = event.client
        self.assertEqual(client.phone, 'BY-88213')

        self.remap(RIGHT)
        self.replay(event)

        client.refresh_from_db()
        self.assertEqual(client.phone, '+971501234567')
        self.assertEqual(Client.objects.count(), 1)
        self.assertEqual(event.client_id, client.id)

    def test_the_untouched_fields_stay_untouched(self):
        event = self.deliver()
        client = event.client
        before = (client.owner_id, client.uncontacted, client.source, client.created_at)

        self.remap(RIGHT)
        self.replay(event)

        client.refresh_from_db()
        self.assertEqual(client.owner_id, before[0])
        self.assertEqual(client.uncontacted, before[1])
        self.assertEqual(client.source, before[2])
        self.assertEqual(client.created_at, before[3])

    def test_a_hand_corrected_field_is_overwritten(self):
        """The accepted cost of "re-derive from source". Asserted so nobody
        later turns a replay into a merge."""
        event = self.deliver()
        client = event.client
        client.name = 'Hand corrected by an agent'
        client.save()

        self.remap(RIGHT)
        self.replay(event)

        client.refresh_from_db()
        self.assertEqual(client.name, 'Fatima Al-Rashid')

    def test_custom_fields_update_rather_than_accumulate(self):
        self.remap(RIGHT)
        event = self.deliver()

        self.remap({**RIGHT, 'custom:Property Reference': 'enquirer.fullName'})
        self.replay(event)

        values = CustomFieldValue.objects.filter(client=event.client)
        self.assertEqual(values.count(), 1)
        self.assertEqual(values.get().value, 'Fatima Al-Rashid')

    def test_the_phone_uses_the_adapters_current_region(self):
        """Not the region that was in force at ingest."""
        self.remap(RIGHT)
        event = self.deliver()
        self.assertEqual(event.client.phone, '+971501234567')

        self.adapter.default_region = 'GB'
        self.adapter.save()
        self.replay(event)

        event.client.refresh_from_db()
        self.assertEqual(event.client.phone, '0501234567')

    def test_the_stored_payload_is_never_written_to(self):
        """Replay reads it. It must never touch it."""
        event = self.deliver()
        before = load_payload('bayut')

        self.remap(RIGHT)
        self.replay(event)

        event.refresh_from_db()
        self.assertEqual(event.raw_payload, before)


class ReplayEntryTests(ReplayTestCase):
    def test_a_replay_writes_exactly_one_entry(self):
        event = self.deliver()
        before = set(event.client.activities.values_list('id', flat=True))

        self.remap(RIGHT)
        self.replay(event)

        added = event.client.activities.exclude(id__in=before)
        self.assertEqual(added.count(), 1)
        self.assertEqual(added.get().type, ActivityType.REPLAY)
        self.assertIsNone(added.get().performed_by)

    def test_a_replay_does_not_reassign_or_re_announce(self):
        event = self.deliver()
        self.remap(RIGHT)
        self.replay(event)

        types = list(event.client.activities.values_list('type', flat=True))
        self.assertEqual(types.count(ActivityType.STATUS_CHANGE), 1)
        self.assertEqual(types.count(ActivityType.ASSIGNMENT), 1)

    def test_a_replay_entry_cannot_be_edited(self):
        event = self.deliver()
        self.remap(RIGHT)
        self.replay(event)
        entry = Activity.objects.get(type=ActivityType.REPLAY)

        response = self.client.patch(
            f'{self.ACTIVITIES_URL}/{entry.id}',
            {'title': 'Rewritten'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)

    def test_the_locked_types_test_covers_replay_without_being_told(self):
        """The claimed payoff of deriving test cases from the enum. It is
        invisible when it works, so it is asserted directly."""
        self.assertIn(ActivityType.REPLAY, LOCKED_TYPES)

    def test_a_parked_lead_that_now_works_is_created_not_remapped(self):
        """No client existed, so from its point of view this is a first
        arrival — it gets the normal two entries and no replay entry."""
        self.remap({'name': 'nowhere.at.all'})
        event = self.deliver()

        self.remap(RIGHT)
        self.replay(event)

        event.refresh_from_db()
        types = set(event.client.activities.values_list('type', flat=True))
        self.assertEqual(
            types,
            {ActivityType.STATUS_CHANGE, ActivityType.ASSIGNMENT},
        )
        self.assertIsNotNone(event.client.owner)


class NothingUsableTests(ReplayTestCase):
    def snapshot(self, client):
        client.refresh_from_db()
        return {
            field.name: getattr(client, field.name)
            for field in Client._meta.fields
        }

    def test_a_replay_that_resolves_nothing_changes_nothing(self):
        """Every field compared, not the two expected to move."""
        event = self.deliver()
        before = self.snapshot(event.client)

        self.remap({'name': 'nowhere.at.all'})
        self.assertEqual(self.replay(event).status_code, 400)

        self.assertEqual(self.snapshot(event.client), before)

    def test_the_status_holds_but_the_reason_is_recorded(self):
        """A complaint recorded without a state change.

        The note left over from ingest is cleared first — otherwise this
        passes on that and proves nothing about the refusal.
        """
        event = self.deliver()
        LeadEvent.objects.filter(pk=event.pk).update(error='')

        self.remap({'name': 'nowhere.at.all'})
        self.replay(event)

        event.refresh_from_db()
        self.assertEqual(event.status, LeadEventStatus.PROCESSED)
        self.assertTrue(event.error.strip())

    def test_no_entry_records_that_nothing_happened(self):
        event = self.deliver()
        before = Activity.objects.count()

        self.remap({'name': 'nowhere.at.all'})
        self.replay(event)

        self.assertEqual(Activity.objects.count(), before)

    def test_a_replay_never_half_applies(self):
        """Without this, a replay can leave a client with a new name and
        stale custom fields — worse than either outcome alone."""
        self.remap(RIGHT)
        event = self.deliver()
        event.client.name = 'Hand corrected'
        event.client.save()

        with patch(
            'crm.services.ingest._write_custom_fields',
            side_effect=RuntimeError('custom field write failed'),
        ):
            with self.assertRaises(RuntimeError):
                self.replay(event)

        event.client.refresh_from_db()
        self.assertEqual(event.client.name, 'Hand corrected')


class ExistingClientTests(ReplayTestCase):
    def test_a_notes_only_correction_is_allowed_on_an_existing_client(self):
        """The contactability rule decides whether something is worth
        creating. A client that already exists has nothing left to prove."""
        self.remap(RIGHT)
        event = self.deliver()

        self.remap({'notes': 'enquiryType'})
        response = self.replay(event)

        self.assertEqual(response.status_code, 200)
        event.client.refresh_from_db()
        self.assertEqual(event.client.notes, 'VIEWING_REQUEST')
        self.assertEqual(event.client.name, 'Fatima Al-Rashid')


class ScopeAndIdempotencyTests(ReplayTestCase):
    def test_only_a_write_key_may_replay(self):
        event = self.deliver()
        self.remap(RIGHT)

        self.as_read()
        self.assertEqual(self.replay(event).status_code, 403)

        self.as_ingest()
        self.assertEqual(self.replay(event).status_code, 403)

        self.as_anon()
        self.assertEqual(self.replay(event).status_code, 401)

        self.as_write()
        self.assertEqual(self.replay(event).status_code, 200)

    def test_replaying_twice_is_safe_but_still_leaves_two_entries(self):
        """Idempotency is about the client, not the timeline. Asserting both
        halves stops someone suppressing the second entry in its name."""
        event = self.deliver()
        self.remap(RIGHT)

        self.replay(event)
        event.client.refresh_from_db()
        once = (event.client.name, event.client.phone)

        self.replay(event)
        event.client.refresh_from_db()

        self.assertEqual((event.client.name, event.client.phone), once)
        self.assertEqual(
            Activity.objects.filter(type=ActivityType.REPLAY).count(),
            2,
        )

    def test_the_current_mapping_is_used_not_the_one_from_ingest(self):
        """The entire feature, in one assertion."""
        event = self.deliver()
        self.assertEqual(event.client.phone, 'BY-88213')

        self.remap(RIGHT)
        self.replay(event)

        event.client.refresh_from_db()
        self.assertEqual(event.client.phone, '+971501234567')


class CheckpointTests(ReplayTestCase):
    def test_the_whole_story(self):
        """Ingest with a wrong mapping, correct it, replay, and the lead is
        right again without anybody re-entering it."""
        event = self.deliver()
        client_id = event.client_id
        self.assertEqual(event.client.phone, 'BY-88213')
        self.assertEqual(event.client.owner, self.priya)

        self.remap(RIGHT)
        self.assertEqual(self.replay(event).status_code, 200)

        event.refresh_from_db()
        client = Client.objects.get()

        self.assertEqual(client.id, client_id)
        self.assertEqual(client.phone, '+971501234567')
        self.assertEqual(client.owner, self.priya)
        self.assertEqual(
            client.activities.filter(type=ActivityType.REPLAY).count(),
            1,
        )
