import json
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.test import TestCase

from crm.constants import AGENTS_GROUP_NAME, ActivityType, LeadEventStatus
from crm.models import Activity, Client, CustomFieldValue, LeadEvent, SourceAdapter
from crm.tests.base import ApiTestCase
from crm.tests.test_mapping import MAPPINGS, load_payload


class IngestTestCase(ApiTestCase):
    """One adapter, two agents, an INGEST key."""

    def setUp(self):
        self.adapter = SourceAdapter.objects.create(
            slug='bayut',
            name='Bayut',
            default_region='AE',
            mapping=MAPPINGS['bayut'],
        )
        group = Group.objects.create(name=AGENTS_GROUP_NAME)
        self.priya = User.objects.create_user('priya', first_name='Priya')
        self.ahmed = User.objects.create_user('ahmed', first_name='Ahmed')
        group.user_set.add(self.priya, self.ahmed)
        self.as_ingest()

    def deliver(self, payload=None, slug='bayut'):
        return self.client.post(
            f'{self.INGEST_URL}/{slug}',
            payload if payload is not None else load_payload('bayut'),
            format='json',
        )


class StatusCodeTests(IngestTestCase):
    def test_a_real_lead_is_201(self):
        self.assertEqual(self.deliver().status_code, 201)

    def test_a_repeat_delivery_is_202(self):
        self.deliver()
        self.assertEqual(self.deliver().status_code, 202)

    def test_a_parked_lead_is_202(self):
        self.assertEqual(self.deliver({'nothing': 'here'}).status_code, 202)

    def test_an_unknown_slug_is_404(self):
        self.assertEqual(self.deliver(slug='bayutt').status_code, 404)

    def test_a_mapping_that_resolves_nothing_is_not_a_500(self):
        self.adapter.mapping = {'name': 'nowhere.at.all'}
        self.adapter.save()

        response = self.deliver()

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()['status'], LeadEventStatus.FAILED)

    def test_201_always_means_a_client_exists(self):
        """A 201 with no client is the worst failure here — the source
        believes it succeeded."""
        before = Client.objects.count()

        self.assertEqual(self.deliver().status_code, 201)
        self.assertEqual(Client.objects.count(), before + 1)


class ResponseBodyTests(IngestTestCase):
    def test_the_body_holds_exactly_two_keys(self):
        """Equality, not containment — containment passes while a serialiser
        quietly starts returning the customer's name and phone."""
        self.assertEqual(
            set(self.deliver().json()),
            {'lead_event', 'status'},
        )

    def test_the_client_id_is_absent(self):
        """The field most likely to be added "for convenience". It goes to a
        third party."""
        self.assertNotIn('client', self.deliver().json())

    def test_success_and_parked_return_the_same_shape(self):
        """A third party should never have to branch on body structure."""
        created = self.deliver()
        parked = self.deliver({'nothing': 'here'})

        self.assertEqual(created.status_code, 201)
        self.assertEqual(parked.status_code, 202)
        self.assertEqual(set(created.json()), set(parked.json()))


class UnknownSlugTests(IngestTestCase):
    def test_nothing_is_stored_for_a_source_that_does_not_exist(self):
        """The half that gets forgotten. Storing payloads for unknown sources
        would let anyone holding a key fill the table."""
        before = LeadEvent.objects.count()

        self.assertEqual(self.deliver(slug='bayutt').status_code, 404)
        self.assertEqual(LeadEvent.objects.count(), before)

    def test_an_unauthenticated_caller_cannot_enumerate_sources(self):
        """Auth resolves before the slug lookup, so 401 comes first."""
        self.as_anon()
        self.assertEqual(self.deliver(slug='bayutt').status_code, 401)

    def test_the_slug_is_matched_case_insensitively(self):
        self.assertEqual(self.deliver(slug='Bayut').status_code, 201)


class MalformedBodyTests(IngestTestCase):
    def test_json_that_is_not_an_object_is_stored_and_parked(self):
        response = self.client.post(
            f'{self.INGEST_URL}/bayut',
            [{'enquirer': {'fullName': 'Fatima'}}],
            format='json',
        )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()['status'], LeadEventStatus.FAILED)
        self.assertEqual(LeadEvent.objects.count(), 1)

    def test_a_body_that_is_not_json_is_refused_and_not_stored(self):
        """The second deliberate loss path. The column can only hold JSON."""
        response = self.client.post(
            f'{self.INGEST_URL}/bayut',
            'this is not json {{{',
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(LeadEvent.objects.count(), 0)


class ContactabilityTests(IngestTestCase):
    """A lead needs a name, or a way to be reached. The rule is a disjunction,
    so each branch is tested — proving one proves nothing about the others."""

    def deliver_with(self, mapping, payload):
        self.adapter.mapping = mapping
        self.adapter.save()
        return self.deliver(payload)

    def test_a_name_alone_is_enough(self):
        response = self.deliver_with({'name': 'who'}, {'who': 'Fatima Al-Rashid'})

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Client.objects.get().name, 'Fatima Al-Rashid')

    def test_a_phone_alone_is_enough(self):
        response = self.deliver_with({'phone': 'tel'}, {'tel': '0501234567'})

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Client.objects.get().phone, '+971501234567')

    def test_an_email_alone_is_enough(self):
        response = self.deliver_with({'email': 'mail'}, {'mail': 'f@example.ae'})

        self.assertEqual(response.status_code, 201)

    def test_notes_alone_is_not_a_lead(self):
        response = self.deliver_with({'notes': 'msg'}, {'msg': 'Interested'})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(Client.objects.count(), 0)

    def test_an_empty_name_is_not_a_name(self):
        response = self.deliver_with({'name': 'who'}, {'who': ''})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(Client.objects.count(), 0)

    def test_a_whitespace_only_name_is_not_a_name(self):
        response = self.deliver_with({'name': 'who'}, {'who': '   '})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(Client.objects.count(), 0)

    def test_an_unreadable_phone_is_not_a_way_to_reach_anyone(self):
        """2.3 keeps "call me" in the phone field. With nothing else, that is
        not a lead — nobody can ring it."""
        response = self.deliver_with({'phone': 'tel'}, {'tel': 'call me'})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(Client.objects.count(), 0)

    def test_an_unreadable_phone_beside_a_real_name_is_still_a_lead(self):
        response = self.deliver_with(
            {'name': 'who', 'phone': 'tel'},
            {'who': 'Fatima Al-Rashid', 'tel': 'call me'},
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Client.objects.get().phone, 'call me')

    def test_parking_leaves_no_client_and_no_activity(self):
        self.deliver({'nothing': 'here'})

        self.assertEqual(Client.objects.count(), 0)
        self.assertEqual(Activity.objects.count(), 0)

    def test_the_payload_survives_parking_intact(self):
        payload = {'nothing': 'here', 'nested': {'a': [1, 2]}}
        self.deliver(payload)

        self.assertEqual(LeadEvent.objects.get().raw_payload, payload)


class TimelineTests(IngestTestCase):
    def test_a_lead_with_an_agent_gets_exactly_two_entries(self):
        """An extra entry is as wrong as a missing one."""
        self.deliver()
        client = Client.objects.get()

        self.assertEqual(client.activities.count(), 2)
        self.assertCountEqual(
            client.activities.values_list('type', flat=True),
            [ActivityType.STATUS_CHANGE, ActivityType.ASSIGNMENT],
        )

    def test_neither_entry_claims_a_person_performed_it(self):
        self.deliver()

        for activity in Activity.objects.all():
            with self.subTest(type=activity.type):
                self.assertIsNone(activity.performed_by)

    def test_without_agents_there_is_one_entry_and_no_owner(self):
        Group.objects.filter(name=AGENTS_GROUP_NAME).delete()

        self.deliver()
        client = Client.objects.get()

        self.assertIsNone(client.owner)
        self.assertEqual(client.activities.count(), 1)
        self.assertEqual(
            client.activities.get().type,
            ActivityType.STATUS_CHANGE,
        )

    def test_a_duplicate_writes_no_activities(self):
        self.deliver()
        before = Activity.objects.count()

        self.deliver()

        self.assertEqual(Activity.objects.count(), before)

    def test_the_lead_arrives_uncontacted_and_sourced(self):
        self.deliver()
        client = Client.objects.get()

        self.assertTrue(client.uncontacted)
        self.assertEqual(client.source, 'bayut')

    def test_a_custom_field_is_created_on_demand(self):
        self.deliver()

        value = CustomFieldValue.objects.get()
        self.assertEqual(value.field.name, 'Property Reference')
        self.assertEqual(value.value, 'BY-88213')


class TransactionBoundaryTests(IngestTestCase):
    """The reason ingest is not one transaction."""

    def test_the_payload_survives_the_second_block_failing(self):
        """The single most valuable test here: it is what proves replay is
        possible at all. One transaction around everything would roll the
        payload back and leave nothing to replay from."""
        with patch(
            'crm.services.ingest._create_client',
            side_effect=RuntimeError('database went away'),
        ):
            response = self.deliver()

        self.assertEqual(response.status_code, 202)

        event = LeadEvent.objects.get()
        self.assertEqual(event.status, LeadEventStatus.FAILED)
        self.assertEqual(event.raw_payload, load_payload('bayut'))
        self.assertIn('database went away', event.error)

        self.assertEqual(Client.objects.count(), 0)
        self.assertEqual(Activity.objects.count(), 0)

    def test_the_second_block_is_all_or_nothing(self):
        """A client with no timeline is silent corruption that nothing else
        in this suite would notice."""
        with patch.object(
            Activity.objects,
            'create',
            side_effect=RuntimeError('activity write failed'),
        ):
            response = self.deliver()

        self.assertEqual(response.status_code, 202)
        self.assertEqual(Client.objects.count(), 0)
        self.assertEqual(LeadEvent.objects.get().status, LeadEventStatus.FAILED)

    def test_a_mapper_failure_also_leaves_the_payload(self):
        with patch(
            'crm.services.ingest.apply_mapping',
            side_effect=ValueError('mapping blew up'),
        ):
            response = self.deliver()

        self.assertEqual(response.status_code, 202)
        event = LeadEvent.objects.get()
        self.assertEqual(event.status, LeadEventStatus.FAILED)
        self.assertEqual(event.raw_payload, load_payload('bayut'))


class ReasonTests(IngestTestCase):
    """Two obligations carried in from earlier sub-phases."""

    def test_every_parked_lead_carries_a_reason(self):
        failures = [
            {'nothing': 'here'},
            {'enquirer': {}},
            [],
        ]
        for payload in failures:
            with self.subTest(payload=payload):
                self.deliver(payload)

        parked = LeadEvent.objects.filter(status=LeadEventStatus.FAILED)
        self.assertEqual(parked.count(), len(failures))
        for event in parked:
            self.assertTrue(event.error.strip())

    def test_an_exception_with_no_message_still_produces_a_reason(self):
        """The database refuses a parked lead with no explanation, and plenty
        of exceptions carry no text of their own."""
        with patch(
            'crm.services.ingest._create_client',
            side_effect=RuntimeError(),
        ):
            self.deliver()

        self.assertEqual(LeadEvent.objects.get().error, 'RuntimeError')

    def test_a_lead_with_no_phone_produces_no_phone_note(self):
        """normalise_phone reports failure for an absent number too. Without
        the guard, every email-only lead looks like a junk source."""
        self.adapter.mapping = {'name': 'who', 'email': 'mail'}
        self.adapter.save()

        self.deliver({'who': 'Fatima Al-Rashid', 'mail': 'f@example.ae'})

        self.assertEqual(LeadEvent.objects.get().error, '')

    def test_a_junk_phone_is_noted_on_an_otherwise_successful_lead(self):
        """A PROCESSED row is allowed to carry an error. It reads as a
        contradiction, so it is asserted deliberately rather than discovered.
        """
        self.adapter.mapping = {'name': 'who', 'phone': 'tel'}
        self.adapter.save()

        response = self.deliver({'who': 'Fatima Al-Rashid', 'tel': '0511234567'})

        self.assertEqual(response.status_code, 201)
        event = LeadEvent.objects.get()
        self.assertEqual(event.status, LeadEventStatus.PROCESSED)
        self.assertIn('0511234567', event.error)


class DuplicateTests(IngestTestCase):
    def test_the_same_payload_twice_makes_one_client_and_two_rows(self):
        self.deliver()
        self.deliver()

        self.assertEqual(Client.objects.count(), 1)
        self.assertEqual(LeadEvent.objects.count(), 2)

        fingerprints = set(LeadEvent.objects.values_list('fingerprint', flat=True))
        self.assertEqual(len(fingerprints), 1)

    def test_the_same_payload_from_another_source_is_a_separate_lead(self):
        """Scoping asserted end to end rather than at the model layer."""
        SourceAdapter.objects.create(
            slug='website',
            name='Website',
            mapping=MAPPINGS['bayut'],
        )

        self.assertEqual(self.deliver().status_code, 201)
        self.assertEqual(self.deliver(slug='website').status_code, 201)
        self.assertEqual(Client.objects.count(), 2)

    def test_five_identical_deliveries_are_visible_as_five(self):
        """2.1's diagnostic claim, proven where it matters."""
        for _ in range(5):
            self.deliver()

        self.assertEqual(Client.objects.count(), 1)
        self.assertEqual(LeadEvent.objects.count(), 5)
        self.assertEqual(
            LeadEvent.objects.filter(status=LeadEventStatus.DUPLICATE).count(),
            4,
        )


class AllFourSourcesTests(ApiTestCase):
    """Every payload, its real mapping, one pool of agents."""

    def setUp(self):
        group = Group.objects.create(name=AGENTS_GROUP_NAME)
        for name in ('priya', 'ahmed', 'omar', 'sara'):
            group.user_set.add(User.objects.create_user(name))

        for slug, mapping in MAPPINGS.items():
            SourceAdapter.objects.create(
                slug=slug,
                name=slug.title(),
                mapping=mapping,
            )
        self.as_ingest()

    def test_four_sources_become_four_clients_on_four_agents(self):
        for slug in MAPPINGS:
            with self.subTest(source=slug):
                response = self.client.post(
                    f'{self.INGEST_URL}/{slug}',
                    load_payload(slug),
                    format='json',
                )
                self.assertEqual(response.status_code, 201)

        clients = Client.objects.all()
        self.assertEqual(clients.count(), 4)

        self.assertEqual(
            set(clients.values_list('phone', flat=True)),
            {'+971501234567'},
        )
        self.assertEqual(
            len(set(clients.values_list('owner', flat=True))),
            4,
        )
        for client in clients:
            with self.subTest(source=client.source):
                self.assertEqual(client.activities.count(), 2)
