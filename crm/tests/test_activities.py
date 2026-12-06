from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from crm.constants import EDITABLE_ACTIVITY_TYPES, ActivityType
from crm.models import Activity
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
