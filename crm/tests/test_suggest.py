from types import SimpleNamespace
from unittest.mock import patch

import httpx2
from django.contrib.auth.models import Group, User
from django.test import override_settings
from openai import APITimeoutError, InternalServerError, RateLimitError

from crm.constants import AGENTS_GROUP_NAME, MAX_SAMPLE_PAYLOAD_BYTES
from crm.models import Client, LeadEvent, SourceAdapter
from crm.services.suggest import ProposedMapping, ProposedRule
from crm.tests.base import ApiTestCase
from crm.tests.test_mapping import load_payload

FAKE_KEY = 'sk-test-this-is-not-a-real-key-000000'
REQUEST = httpx2.Request('POST', 'https://api.openai.com/v1/responses')

BAYUT_RULES = [
    {'destination': 'name', 'path': 'enquirer.fullName',
     'confidence': 0.95, 'reason': 'Full name of the enquirer.'},
    {'destination': 'phone', 'path': 'enquirer.mobileNo',
     'confidence': 0.93, 'reason': 'Mobile number in local format.'},
    {'destination': 'email', 'path': 'enquirer.emailAddress',
     'confidence': 0.94, 'reason': 'Email address of the enquirer.'},
    {'destination': 'custom:Property Reference', 'path': 'propRef',
     'confidence': 0.88, 'reason': 'The listing the enquiry is about.'},
]


def fake_reply(rules, usage=True):
    """What the SDK hands back once it has parsed the model's answer."""
    return SimpleNamespace(
        output_parsed=ProposedMapping(
            rules=[ProposedRule(**rule) for rule in rules],
        ),
        usage=SimpleNamespace(
            input_tokens=880,
            output_tokens=140,
            total_tokens=1020,
        ) if usage else None,
    )


@override_settings(OPENAI_API_KEY=FAKE_KEY)
class SuggestTestCase(ApiTestCase):
    """The upstream client is mocked throughout. No test here spends money."""

    def setUp(self):
        self.as_write()

    def suggest(self, rules=None, payload=None, side_effect=None, reply=None):
        with patch('crm.services.suggest.OpenAI') as factory:
            parse = factory.return_value.responses.parse
            if side_effect is not None:
                parse.side_effect = side_effect
            else:
                parse.return_value = reply or fake_reply(rules or BAYUT_RULES)

            response = self.client.post(
                self.SUGGEST_URL,
                payload if payload is not None else load_payload('bayut'),
                format='json',
            )

        self.factory = factory
        self.parse = parse
        return response


class OneCallTests(SuggestTestCase):
    def test_exactly_one_upstream_call(self):
        """A per-field loop would pass every other test here and cost real
        money on a large payload."""
        self.suggest()
        self.assertEqual(self.parse.call_count, 1)

    def test_the_configured_timeout_is_used(self):
        """Without this a hung upstream hangs the request forever and nothing
        fails loudly."""
        self.suggest()
        self.assertEqual(
            self.factory.call_args.kwargs['timeout'],
            30,
        )


class ReadyToSaveTests(SuggestTestCase):
    def test_the_mapping_is_a_lookup_and_the_proposals_are_a_list(self):
        body = self.suggest().json()

        self.assertIsInstance(body['mapping'], dict)
        self.assertEqual(body['mapping']['name'], 'enquirer.fullName')
        self.assertEqual(
            set(body['accepted'][0]),
            {'destination', 'path', 'confidence', 'reason',
             'verdict', 'rejected_because'},
        )

    def test_suggest_then_save_then_ingest(self):
        """The checkpoint, and the only test proving the two mapping formats
        genuinely convert. The literal object from the response is saved —
        not a hand-written equivalent."""
        proposed = self.suggest().json()['mapping']

        SourceAdapter.objects.create(slug='bayut', name='Bayut')
        saved = self.client.patch(
            f'{self.ADAPTERS_URL}/bayut',
            {'mapping': proposed},
            format='json',
        )
        self.assertEqual(saved.status_code, 200)

        group = Group.objects.create(name=AGENTS_GROUP_NAME)
        group.user_set.add(User.objects.create_user('priya'))

        self.as_ingest()
        delivered = self.client.post(
            f'{self.INGEST_URL}/bayut',
            load_payload('bayut'),
            format='json',
        )

        self.assertEqual(delivered.status_code, 201)
        client = Client.objects.get()
        self.assertEqual(client.name, 'Fatima Al-Rashid')
        self.assertEqual(client.phone, '+971501234567')

    def test_a_rejected_rule_is_listed_but_never_saved(self):
        body = self.suggest(rules=BAYUT_RULES + [
            {'destination': 'notes', 'path': 'nowhere.at.all',
             'confidence': 0.4, 'reason': 'Guessed.'},
        ]).json()

        self.assertNotIn('notes', body['mapping'])
        self.assertIn(
            'notes',
            [rule['destination'] for rule in body['rejected']],
        )


class RejectionTests(SuggestTestCase):
    def rejection_for(self, destination, path='enquirer.fullName', confidence=0.9):
        body = self.suggest(rules=[{
            'destination': destination,
            'path': path,
            'confidence': confidence,
            'reason': 'Proposed by the model.',
        }]).json()
        return body

    def test_a_path_that_resolves_to_nothing_is_rejected(self):
        body = self.rejection_for('name', path='enquirer.doesNotExist')

        self.assertEqual(body['mapping'], {})
        self.assertIn('resolve', body['rejected'][0]['rejected_because'])

    def test_a_path_landing_on_an_object_is_rejected_for_a_real_field(self):
        """A dictionary cannot go in a name. Catching it here beats letting
        it through to be silently unresolved on every future lead."""
        body = self.rejection_for('name', path='enquirer')

        self.assertEqual(body['mapping'], {})
        self.assertTrue(body['rejected'][0]['rejected_because'])

    def test_an_object_is_fine_for_a_custom_field(self):
        body = self.rejection_for('custom:Enquirer', path='enquirer')

        self.assertEqual(body['mapping'], {'custom:Enquirer': 'enquirer'})

    def test_system_owned_destinations_are_rejected_by_name(self):
        """The Bayut payload contains "listingAgent": "Mohammed K", so a model
        has an obvious reason to propose owner. This is the only thing between
        that and a payload assigning its own agent."""
        for destination in ('owner', 'uncontacted', 'source'):
            with self.subTest(destination=destination):
                body = self.rejection_for(destination, path='listingAgent')

                self.assertEqual(body['mapping'], {})
                self.assertTrue(body['rejected'][0]['rejected_because'])

    def test_any_custom_destination_is_accepted(self):
        body = self.rejection_for('custom:Enquiry Type', path='enquiryType')
        self.assertEqual(body['mapping'], {'custom:Enquiry Type': 'enquiryType'})

    def test_every_rejection_carries_a_reason(self):
        body = self.suggest(rules=[
            {'destination': 'owner', 'path': 'listingAgent',
             'confidence': 0.5, 'reason': 'x'},
            {'destination': 'name', 'path': 'nope.nope',
             'confidence': 0.5, 'reason': 'x'},
            {'destination': 'phone', 'path': 'enquirer[',
             'confidence': 0.5, 'reason': 'x'},
        ]).json()

        self.assertEqual(len(body['rejected']), 3)
        for rule in body['rejected']:
            with self.subTest(destination=rule['destination']):
                self.assertTrue(rule['rejected_because'].strip())

    def test_everything_rejected_is_still_a_200_with_an_empty_mapping(self):
        """A model that guessed badly is not a failure of this endpoint."""
        response = self.suggest(rules=[
            {'destination': 'name', 'path': 'nope.nope',
             'confidence': 0.2, 'reason': 'Guessed.'},
        ])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['mapping'], {})


class DuplicateDestinationTests(SuggestTestCase):
    def test_the_stronger_rule_wins_and_the_other_is_reported(self):
        """A dict would silently keep whichever came last."""
        body = self.suggest(rules=[
            {'destination': 'name', 'path': 'listingAgent',
             'confidence': 0.30, 'reason': 'Could be a name.'},
            {'destination': 'name', 'path': 'enquirer.fullName',
             'confidence': 0.95, 'reason': 'Clearly the enquirer.'},
        ]).json()

        self.assertEqual(body['mapping'], {'name': 'enquirer.fullName'})
        self.assertEqual(len(body['rejected']), 1)
        self.assertEqual(body['rejected'][0]['path'], 'listingAgent')
        self.assertTrue(body['rejected'][0]['rejected_because'].strip())


class NeverWritesTests(SuggestTestCase):
    def test_an_existing_adapter_is_untouched(self):
        adapter = SourceAdapter.objects.create(
            slug='bayut',
            name='Bayut',
            mapping={'name': 'hand.tuned'},
        )

        self.suggest()

        adapter.refresh_from_db()
        self.assertEqual(adapter.mapping, {'name': 'hand.tuned'})

    def test_nothing_is_created(self):
        """Suggest is not ingest, and a sample is not a delivery."""
        self.suggest()

        self.assertEqual(SourceAdapter.objects.count(), 0)
        self.assertEqual(LeadEvent.objects.count(), 0)
        self.assertEqual(Client.objects.count(), 0)

    def test_two_calls_leave_the_database_identical(self):
        """Catches any caching-by-writing shortcut."""
        self.suggest()
        self.suggest()

        self.assertEqual(SourceAdapter.objects.count(), 0)
        self.assertEqual(LeadEvent.objects.count(), 0)


class PayloadIsSentAsIsTests(SuggestTestCase):
    def test_the_values_go_upstream_including_the_phone_number(self):
        """Pinned so that deciding to redact later is a deliberate test change
        rather than a silent behaviour change — this tradeoff is going in the
        README as a known one."""
        self.suggest()

        sent = self.parse.call_args.kwargs['input']
        self.assertIn('0501234567', sent)
        self.assertIn('Fatima Al-Rashid', sent)


class FailingSafelyTests(SuggestTestCase):
    @override_settings(OPENAI_API_KEY='')
    def test_without_a_key_this_endpoint_fails_and_nothing_else_does(self):
        adapter = SourceAdapter.objects.create(
            slug='bayut',
            name='Bayut',
            mapping={'name': 'enquirer.fullName', 'phone': 'enquirer.mobileNo'},
        )
        Group.objects.create(name=AGENTS_GROUP_NAME).user_set.add(
            User.objects.create_user('priya'),
        )

        refused = self.client.post(
            self.SUGGEST_URL,
            load_payload('bayut'),
            format='json',
        )
        self.assertEqual(refused.status_code, 503)

        # "Breaks nothing else" is the claim, so it is asserted against the
        # other endpoints rather than inferred.
        self.as_ingest()
        delivered = self.client.post(
            f'{self.INGEST_URL}/bayut',
            load_payload('bayut'),
            format='json',
        )
        self.assertEqual(delivered.status_code, 201)

        self.as_write()
        self.assertEqual(self.client.get(self.CLIENTS_URL).status_code, 200)

        event = LeadEvent.objects.get()
        replayed = self.client.post(
            f'{self.LEAD_EVENTS_URL}/{event.id}/replay',
        )
        self.assertEqual(replayed.status_code, 200)
        self.assertEqual(adapter.slug, 'bayut')

    def test_a_timeout_is_reported_not_raised(self):
        response = self.suggest(side_effect=APITimeoutError(request=REQUEST))
        self.assertEqual(response.status_code, 503)

    def test_a_rate_limit_asks_the_caller_to_wait(self):
        """The one upstream failure where retrying is actually useful."""
        response = self.suggest(side_effect=RateLimitError(
            'slow down',
            response=httpx2.Response(429, request=REQUEST),
            body=None,
        ))
        self.assertEqual(response.status_code, 429)

    def test_an_upstream_outage_is_a_503(self):
        response = self.suggest(side_effect=InternalServerError(
            'boom',
            response=httpx2.Response(500, request=REQUEST),
            body=None,
        ))
        self.assertEqual(response.status_code, 503)

    def test_an_unparseable_reply_is_handled(self):
        """The likeliest real failure and the easiest to forget."""
        response = self.suggest(reply=SimpleNamespace(output_parsed=None, usage=None))
        self.assertEqual(response.status_code, 503)

    def test_an_error_never_echoes_the_key(self):
        """The kind of leak that only ever shows up in someone else's logs."""
        response = self.suggest(side_effect=RateLimitError(
            f'quota exceeded for {FAKE_KEY}',
            response=httpx2.Response(429, request=REQUEST),
            body=None,
        ))

        self.assertNotIn(FAKE_KEY, str(response.content))


class GuardTests(SuggestTestCase):
    def test_an_oversize_sample_is_refused_before_paying_for_it(self):
        """A limit that rejects after the call is a validation rule, not a
        guard."""
        huge = {'blob': 'x' * (MAX_SAMPLE_PAYLOAD_BYTES + 1)}

        response = self.suggest(payload=huge)

        self.assertEqual(response.status_code, 400)
        self.parse.assert_not_called()

    def test_a_sample_that_is_not_an_object_is_refused_before_the_call(self):
        response = self.suggest(payload=['not', 'an', 'object'])

        self.assertEqual(response.status_code, 400)
        self.parse.assert_not_called()

    def test_only_a_write_key_may_ask_for_a_suggestion(self):
        for scope, expected in (('read', 403), ('ingest', 403), ('anon', 401)):
            with self.subTest(scope=scope):
                getattr(self, f'as_{scope}')()
                response = self.client.post(
                    self.SUGGEST_URL,
                    load_payload('bayut'),
                    format='json',
                )
                self.assertEqual(response.status_code, expected)
