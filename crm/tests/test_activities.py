from datetime import timedelta
from unittest import mock

from django.db import IntegrityError, transaction
from django.utils import timezone

from crm.constants import (
    CONTACT_ACTIVITY_TYPES,
    EDITABLE_ACTIVITY_TYPES,
    SYSTEM_ACTIVITY_TYPES,
    ActivityType,
)
from crm.models import Activity, Client
from crm.services.demo_data import seed
from crm.services.timeline import record
from crm.tests.base import ApiTestCase

EDITABLE_TYPES = sorted(t.value for t in EDITABLE_ACTIVITY_TYPES)
LOCKED_TYPES = sorted(set(ActivityType.values) - set(EDITABLE_TYPES))


class ActivityEditabilityTests(ApiTestCase):
    """Written-about activities can be corrected. Sent and system-recorded
    ones cannot — the timeline has to reflect what actually happened."""

    def setUp(self):
        self.crm_client = self.make_crm_client()
        self.as_write()

    def make_activity(self, activity_type):
        return Activity.objects.create(
            client=self.crm_client,
            type=activity_type,
            title='As recorded',
            occurred_at=timezone.now(),
        )

    def test_editable_types_accept_a_patch(self):
        for activity_type in EDITABLE_TYPES:
            with self.subTest(type=activity_type):
                activity = self.make_activity(activity_type)
                response = self.client.patch(
                    f'{self.ACTIVITIES_URL}/{activity.id}',
                    {'title': 'Corrected'},
                    format='json',
                )
                self.assertEqual(response.status_code, 200)
                activity.refresh_from_db()
                self.assertEqual(activity.title, 'Corrected')

    def test_locked_types_refuse_a_patch(self):
        # Derived from the enum rather than listed by hand, so a type added in
        # a later phase is covered the moment it exists.
        self.assertTrue(LOCKED_TYPES)

        for activity_type in LOCKED_TYPES:
            with self.subTest(type=activity_type):
                activity = self.make_activity(activity_type)
                response = self.client.patch(
                    f'{self.ACTIVITIES_URL}/{activity.id}',
                    {'title': 'Rewritten'},
                    format='json',
                )
                self.assertEqual(response.status_code, 403)
                activity.refresh_from_db()
                self.assertEqual(activity.title, 'As recorded')

    def test_a_put_is_refused_too(self):
        activity = self.make_activity(ActivityType.ASSIGNMENT)
        response = self.client.put(
            f'{self.ACTIVITIES_URL}/{activity.id}',
            {
                'client': str(self.crm_client.id),
                'type': ActivityType.ASSIGNMENT,
                'occurred_at': activity.occurred_at.isoformat(),
                'title': 'Rewritten',
            },
            format='json',
        )
        self.assertEqual(response.status_code, 403)
        activity.refresh_from_db()
        self.assertEqual(activity.title, 'As recorded')

    def test_editable_is_exposed_on_the_wire(self):
        """A caller can tell whether a PATCH will be allowed without having
        to attempt one."""
        locked = self.make_activity(ActivityType.STATUS_CHANGE)
        editable = self.make_activity(ActivityType.NOTE)

        self.as_read()
        results = self.client.get(self.ACTIVITIES_URL).json()['results']
        by_id = {row['id']: row for row in results}

        self.assertFalse(by_id[str(locked.id)]['editable'])
        self.assertTrue(by_id[str(editable.id)]['editable'])

    def test_scope_is_checked_before_editability(self):
        """A read-only key patching an editable activity hears about the key,
        not about the timeline. Permissions run before the view handler."""
        activity = self.make_activity(ActivityType.NOTE)
        self.as_read()

        response = self.client.patch(
            f'{self.ACTIVITIES_URL}/{activity.id}',
            {'title': 'Corrected'},
            format='json',
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json()['detail'],
            'This API key is read-only.',
        )


class ActivityOrderingTests(ApiTestCase):
    def test_timeline_reads_in_occurred_order_not_creation_order(self):
        """A call gets logged a day late and a meeting booked a week ahead,
        so the order things were typed is not the order they happened."""
        crm_client = self.make_crm_client()
        now = timezone.now()

        logged_late = Activity.objects.create(
            client=crm_client,
            type=ActivityType.PHONE_CALL,
            occurred_at=now - timedelta(days=3),
        )
        booked_ahead = Activity.objects.create(
            client=crm_client,
            type=ActivityType.MEETING,
            occurred_at=now + timedelta(days=7),
        )
        noted_today = Activity.objects.create(
            client=crm_client,
            type=ActivityType.NOTE,
            occurred_at=now,
        )

        self.as_read()
        results = self.client.get(self.ACTIVITIES_URL).json()['results']

        self.assertEqual(
            [row['id'] for row in results],
            [str(booked_ahead.id), str(noted_today.id), str(logged_late.id)],
        )


class ActivityTypeConstraintTests(ApiTestCase):
    def test_api_rejects_an_unknown_type(self):
        crm_client = self.make_crm_client()
        self.as_write()

        response = self.client.post(
            self.ACTIVITIES_URL,
            {
                'client': str(crm_client.id),
                'type': 'NONSENSE',
                'occurred_at': timezone.now().isoformat(),
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('type', response.json())

    def test_database_refuses_an_unknown_type(self):
        """The serialiser catches this first. The CheckConstraint is what
        holds if anything ever writes to the table directly."""
        crm_client = self.make_crm_client()

        with self.assertRaises(IntegrityError), transaction.atomic():
            Activity.objects.create(
                client=crm_client,
                type='NONSENSE',
                occurred_at=timezone.now(),
            )

class ContactClearsTheFlagTests(ApiTestCase):
    """Logging contact retires the lead, and the timeline says it happened.

    The flag and `last_activity_at` both change silently. The status-change
    row is the only visible record that this person stopped being a new lead,
    which is why it is written at all.
    """

    def setUp(self):
        self.lead = self.make_crm_client('Nobody has called', uncontacted=True)
        self.as_write()

    def log(self, activity_type, occurred_at=None, client=None, **extra):
        return self.client.post(
            self.ACTIVITIES_URL,
            {
                'client': str((client or self.lead).id),
                'type': activity_type,
                'occurred_at': (occurred_at or timezone.now()).isoformat(),
                **extra,
            },
            format='json',
        )

    def status_rows(self, client=None):
        return Activity.objects.filter(
            client=client or self.lead, type=ActivityType.STATUS_CHANGE
        )

    def test_a_phone_call_clears_the_flag(self):
        self.assertEqual(self.log(ActivityType.PHONE_CALL).status_code, 201)

        self.lead.refresh_from_db()
        self.assertFalse(self.lead.uncontacted)

    def test_the_same_request_moves_last_activity_at(self):
        happened = timezone.now()

        self.log(ActivityType.PHONE_CALL, occurred_at=happened)

        self.lead.refresh_from_db()
        self.assertEqual(self.lead.last_activity_at, happened)

    def test_the_same_request_records_the_change_on_the_timeline(self):
        self.log(ActivityType.PHONE_CALL)

        self.assertEqual(self.status_rows().count(), 1)

    def test_every_contact_type_does_all_three(self):
        """Run per type so that adding one later cannot quietly skip this."""
        for activity_type in sorted(CONTACT_ACTIVITY_TYPES):
            with self.subTest(type=activity_type):
                lead = self.make_crm_client('Fresh lead', uncontacted=True)
                happened = timezone.now()

                response = self.log(activity_type, occurred_at=happened, client=lead)

                self.assertEqual(response.status_code, 201)
                lead.refresh_from_db()
                self.assertFalse(lead.uncontacted)
                self.assertEqual(lead.last_activity_at, happened)
                self.assertEqual(self.status_rows(lead).count(), 1)

    def test_a_note_contacts_nobody(self):
        """Something done about a lead, not to them. They are still waiting."""
        self.log(ActivityType.NOTE)

        self.lead.refresh_from_db()
        self.assertTrue(self.lead.uncontacted)
        self.assertEqual(self.status_rows().count(), 0)

    def test_a_note_still_counts_as_activity(self):
        """`last_activity_at` answers "when did anything last happen", which
        is a different question from "has anyone been contacted"."""
        happened = timezone.now()

        self.log(ActivityType.NOTE, occurred_at=happened)

        self.lead.refresh_from_db()
        self.assertEqual(self.lead.last_activity_at, happened)

    def test_contacting_an_already_contacted_client_adds_no_second_row(self):
        reached = self.make_crm_client('Spoken to already', uncontacted=False)
        happened = timezone.now()

        self.log(ActivityType.PHONE_CALL, occurred_at=happened, client=reached)

        reached.refresh_from_db()
        self.assertEqual(reached.last_activity_at, happened)
        self.assertEqual(self.status_rows(reached).count(), 0)

    def test_two_calls_leave_exactly_one_status_change(self):
        self.log(ActivityType.PHONE_CALL)
        self.log(ActivityType.PHONE_CALL)

        self.assertEqual(self.status_rows().count(), 1)

    def test_the_whole_change_is_one_transaction(self):
        """A flag that flipped without the row explaining it, or a row without
        the flag, is worse than the write failing outright."""
        before = Activity.objects.filter(client=self.lead).count()
        real_create = Activity.objects.create
        attempts = []

        def write_once_then_fail(**fields):
            """The call lands for real; the status change behind it does not.

            Mocking both writes away would make this test pass without ever
            exercising a rollback — the first entry has to genuinely reach the
            database for its disappearance to mean anything.
            """
            attempts.append(fields)
            if len(attempts) == 1:
                return real_create(**fields)
            raise IntegrityError('no status row for you')

        with mock.patch(
            'crm.services.timeline.Activity.objects.create',
            side_effect=write_once_then_fail,
        ):
            with self.assertRaises(IntegrityError):
                record(self.lead, type=ActivityType.PHONE_CALL,
                       occurred_at=timezone.now())

        self.assertEqual(len(attempts), 2, 'both writes should have been attempted')

        self.lead.refresh_from_db()
        self.assertTrue(self.lead.uncontacted)
        self.assertEqual(Activity.objects.filter(client=self.lead).count(), before)

    def test_nobody_else_is_touched(self):
        bystander = self.make_crm_client('Different person', uncontacted=True)

        self.log(ActivityType.PHONE_CALL)

        bystander.refresh_from_db()
        self.assertTrue(bystander.uncontacted)
        self.assertIsNone(bystander.last_activity_at)


class LastActivityIsMaintainedTests(ApiTestCase):
    """A field that existed since Phase 1 and that only the seeder ever wrote."""

    def setUp(self):
        self.crm_client = self.make_crm_client('Somebody', uncontacted=False)
        self.as_write()

    def log(self, occurred_at, activity_type=ActivityType.PHONE_CALL):
        response = self.client.post(
            self.ACTIVITIES_URL,
            {
                'client': str(self.crm_client.id),
                'type': activity_type,
                'occurred_at': occurred_at.isoformat(),
            },
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.crm_client.refresh_from_db()

    def test_a_client_with_no_history_has_none(self):
        self.assertIsNone(self.crm_client.last_activity_at)

    def test_a_later_entry_moves_it_forward(self):
        first = timezone.now() - timedelta(hours=2)
        self.log(first)
        self.assertEqual(self.crm_client.last_activity_at, first)

        second = timezone.now()
        self.log(second)
        self.assertEqual(self.crm_client.last_activity_at, second)

    def test_a_backdated_entry_does_not_drag_it_backwards(self):
        """Writing up last Tuesday's call today is ordinary. It does not mean
        nothing has happened since."""
        recent = timezone.now()
        self.log(recent)

        self.log(timezone.now() - timedelta(days=7))

        self.assertEqual(self.crm_client.last_activity_at, recent)

    def test_a_future_entry_moves_it_into_the_future(self):
        """A viewing booked next week is genuinely the latest point on the
        timeline. Clamping to now would make the field disagree with the
        history underneath, which is the bug this all exists to avoid."""
        booked = timezone.now() + timedelta(days=7)

        self.log(booked, ActivityType.MEETING)

        self.assertEqual(self.crm_client.last_activity_at, booked)

    def test_the_seeder_is_untouched_by_any_of_this(self):
        """It bulk-creates and never goes through the service, so its own
        `max(times)` still decides. That boundary is the thing being asserted."""
        seed(clients=40, agents=5, batch_size=20, random_seed=20261207)

        for client in Client.objects.exclude(activities=None)[:10]:
            with self.subTest(client=client.pk):
                latest = client.activities.order_by('-occurred_at').first()
                self.assertEqual(client.last_activity_at, latest.occurred_at)


class SystemTypesAreNotWritableTests(ApiTestCase):
    """Assignments and status changes are the system's evidence about itself."""

    def setUp(self):
        self.crm_client = self.make_crm_client()
        self.as_write()

    def post(self, activity_type):
        return self.client.post(
            self.ACTIVITIES_URL,
            {
                'client': str(self.crm_client.id),
                'type': activity_type,
                'occurred_at': timezone.now().isoformat(),
            },
            format='json',
        )

    def test_the_system_types_are_refused_and_named(self):
        for activity_type in sorted(SYSTEM_ACTIVITY_TYPES):
            with self.subTest(type=activity_type):
                response = self.post(activity_type)

                self.assertEqual(response.status_code, 400)
                self.assertIn(
                    ActivityType(activity_type).label, str(response.json()['type'])
                )

    def test_a_write_key_does_not_help(self):
        """A validation rule, not a permission one. There is no key that may
        forge an assignment, because forgeable evidence is not evidence."""
        self.as_write()

        self.assertEqual(self.post(ActivityType.ASSIGNMENT).status_code, 400)

    def test_the_service_writes_its_own_status_change(self):
        lead = self.make_crm_client('Fresh lead', uncontacted=True)

        record(lead, type=ActivityType.PHONE_CALL, occurred_at=timezone.now())

        self.assertTrue(
            lead.activities.filter(type=ActivityType.STATUS_CHANGE).exists()
        )

    def test_a_type_cannot_be_changed_after_the_fact(self):
        """An entry's kind is what happened. Changing a note into a phone call
        rewrites history, and would leave the flag settled on the old answer."""
        note = Activity.objects.create(
            client=self.crm_client,
            type=ActivityType.NOTE,
            title='As recorded',
            occurred_at=timezone.now(),
        )

        response = self.client.patch(
            f'{self.ACTIVITIES_URL}/{note.id}',
            {'type': ActivityType.PHONE_CALL},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        note.refresh_from_db()
        self.assertEqual(note.type, ActivityType.NOTE)

    def test_restating_the_same_type_is_not_a_change(self):
        note = Activity.objects.create(
            client=self.crm_client,
            type=ActivityType.NOTE,
            title='As recorded',
            occurred_at=timezone.now(),
        )

        response = self.client.patch(
            f'{self.ACTIVITIES_URL}/{note.id}',
            {'type': ActivityType.NOTE, 'title': 'Corrected'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)


class NothingIsDeletableTests(ApiTestCase):
    """Append-only. Deleting the only call left a contacted client with no
    sign of contact — the same inconsistency from a third direction."""

    def setUp(self):
        self.crm_client = self.make_crm_client('Somebody', uncontacted=True)
        self.as_write()

    def make(self, activity_type):
        return Activity.objects.create(
            client=self.crm_client,
            type=activity_type,
            title='As recorded',
            occurred_at=timezone.now(),
        )

    def test_no_type_can_be_deleted(self):
        for activity_type in sorted(ActivityType.values):
            with self.subTest(type=activity_type):
                activity = self.make(activity_type)

                response = self.client.delete(f'{self.ACTIVITIES_URL}/{activity.id}')

                self.assertEqual(response.status_code, 405)
                self.assertTrue(Activity.objects.filter(pk=activity.pk).exists())

    def test_the_editability_rule_is_untouched(self):
        editable = self.make(ActivityType.NOTE)
        locked = self.make(ActivityType.CONTENT_FILE)

        self.assertEqual(
            self.client.patch(
                f'{self.ACTIVITIES_URL}/{editable.id}',
                {'title': 'Corrected'}, format='json',
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.patch(
                f'{self.ACTIVITIES_URL}/{locked.id}',
                {'title': 'Rewritten'}, format='json',
            ).status_code,
            403,
        )

    def test_the_services_own_status_change_is_locked_too(self):
        record(self.crm_client, type=ActivityType.PHONE_CALL,
               occurred_at=timezone.now())
        written = self.crm_client.activities.get(type=ActivityType.STATUS_CHANGE)

        self.assertEqual(
            self.client.delete(f'{self.ACTIVITIES_URL}/{written.id}').status_code,
            405,
        )
        self.assertEqual(
            self.client.patch(
                f'{self.ACTIVITIES_URL}/{written.id}',
                {'title': 'Never happened'}, format='json',
            ).status_code,
            403,
        )


class BlankTitleTests(ApiTestCase):
    """A row with no title reads as a blank line on the timeline."""

    def setUp(self):
        self.crm_client = self.make_crm_client()
        self.as_write()

    def title_for(self, activity_type=ActivityType.PHONE_CALL, **extra):
        response = self.client.post(
            self.ACTIVITIES_URL,
            {
                'client': str(self.crm_client.id),
                'type': activity_type,
                'occurred_at': timezone.now().isoformat(),
                **extra,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        return response.json()['title']

    def test_an_empty_title_falls_back_to_the_type(self):
        self.assertEqual(self.title_for(title=''), 'Phone call')

    def test_whitespace_is_not_a_title(self):
        self.assertEqual(self.title_for(title='   '), 'Phone call')

    def test_an_absent_title_falls_back_too(self):
        self.assertEqual(self.title_for(), 'Phone call')

    def test_a_real_title_is_kept_as_sent(self):
        self.assertEqual(
            self.title_for(title='Called about the Marina unit'),
            'Called about the Marina unit',
        )

    def test_the_fallback_reads_as_english_not_as_an_enum(self):
        self.assertEqual(self.title_for(ActivityType.MEETING), 'Meeting')

    def test_the_status_change_row_names_itself(self):
        lead = self.make_crm_client('Fresh lead', uncontacted=True)

        record(lead, type=ActivityType.PHONE_CALL, occurred_at=timezone.now())
        written = lead.activities.get(type=ActivityType.STATUS_CHANGE)

        self.assertTrue(written.title.strip())


class WritePathPermissionTests(ApiTestCase):
    """Who may write, and what a refusal leaves behind."""

    def setUp(self):
        self.lead = self.make_crm_client('Nobody has called', uncontacted=True)

    def post(self, client_id=None):
        return self.client.post(
            self.ACTIVITIES_URL,
            {
                'client': client_id or str(self.lead.id),
                'type': ActivityType.PHONE_CALL,
                'occurred_at': timezone.now().isoformat(),
            },
            format='json',
        )

    def test_a_read_key_writes_nothing_at_all(self):
        self.as_read()

        self.assertEqual(self.post().status_code, 403)

        self.lead.refresh_from_db()
        self.assertTrue(self.lead.uncontacted)
        self.assertEqual(self.lead.activities.count(), 0)

    def test_an_ingest_key_is_refused(self):
        self.as_ingest()

        self.assertEqual(self.post().status_code, 403)

    def test_no_key_is_refused(self):
        self.as_anon()

        self.assertEqual(self.post().status_code, 401)

    def test_an_unknown_client_leaves_no_orphan(self):
        self.as_write()

        response = self.post(client_id='00000000-0000-4000-8000-000000000000')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Activity.objects.count(), 0)

    def test_the_clearing_logic_is_reachable_without_http(self):
        """The viewset only delegates. The rule belongs to the service, and a
        test of the rule should not have to go through a request to reach it."""
        record(self.lead, type=ActivityType.MESSAGE, occurred_at=timezone.now())

        self.lead.refresh_from_db()
        self.assertFalse(self.lead.uncontacted)
