from django.db import IntegrityError, transaction

from crm.constants import LeadEventStatus
from crm.models import LeadEvent
from crm.tests.base import ApiTestCase


class LeadEventDefaultTests(ApiTestCase):
    def test_a_fresh_row_arrives_received_and_otherwise_empty(self):
        event = LeadEvent.objects.create(source='bayut', raw_payload={'a': 1})

        self.assertEqual(event.status, LeadEventStatus.RECEIVED)
        self.assertEqual(event.error, '')
        self.assertEqual(event.fingerprint, '')
        self.assertIsNone(event.client)


class LeadEventStatusConstraintTests(ApiTestCase):
    def test_the_database_refuses_an_unknown_status(self):
        """Django does not validate choices on save, so the CheckConstraint
        is the only thing standing between a typo and a corrupt row."""
        with self.assertRaises(IntegrityError), transaction.atomic():
            LeadEvent.objects.create(
                source='bayut',
                raw_payload={},
                status='PENDING',
            )

    def test_failed_requires_a_reason(self):
        """"The reason is in the error column" should be true by
        construction, not by convention."""
        with self.assertRaises(IntegrityError), transaction.atomic():
            LeadEvent.objects.create(
                source='bayut',
                raw_payload={},
                status=LeadEventStatus.FAILED,
                error='',
            )


class LeadEventFingerprintTests(ApiTestCase):
    """Repeat deliveries are stored and marked, never rejected."""

    def make(self, status=LeadEventStatus.RECEIVED, source='bayut'):
        return LeadEvent.objects.create(
            source=source,
            raw_payload={'enquirer': {'fullName': 'Fatima Al-Rashid'}},
            fingerprint='e3b0c44298fc1c14',
            status=status,
        )

    def test_repeat_deliveries_both_persist(self):
        """The direct assertion that the column is indexed and not unique.
        If anyone adds unique=True, this is what fails."""
        self.make()
        self.make(status=LeadEventStatus.DUPLICATE)

        self.assertEqual(
            LeadEvent.objects.filter(
                source='bayut',
                fingerprint='e3b0c44298fc1c14',
            ).count(),
            2,
        )

    def test_the_original_is_one_query_away(self):
        """No column links a duplicate to its original, because the pair of
        source and fingerprint already finds it. If that took more than one
        query the decision to leave the link out was wrong."""
        original = self.make()
        self.make(status=LeadEventStatus.DUPLICATE)
        self.make(status=LeadEventStatus.DUPLICATE)

        with self.assertNumQueries(1):
            first = LeadEvent.objects.filter(
                source='bayut',
                fingerprint='e3b0c44298fc1c14',
            ).order_by('created_at').first()

        self.assertEqual(first.id, original.id)
