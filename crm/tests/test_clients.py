"""owner_name on a client: who holds this lead, without a second request."""

from datetime import timedelta
from urllib.parse import quote

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from crm.constants import (
    DEFAULT_EMBEDDED_ACTIVITIES,
    MAX_EMBEDDED_ACTIVITIES,
    ActivityType,
)
from crm.models import Activity
from crm.tests.base import ApiTestCase


class OwnerNameTests(ApiTestCase):
    """The denormalised name. `owner` still means the id, everywhere."""

    def setUp(self):
        self.agent = self.make_agent('agent0001', 'Priya', 'Nair')
        self.as_write()

    def test_the_owner_s_name_appears_in_the_list(self):
        self.make_crm_client('Held lead', owner=self.agent)

        row = self.client.get(self.CLIENTS_URL).json()['results'][0]

        self.assertEqual(row['owner'], self.agent.pk)
        self.assertEqual(row['owner_name'], 'Priya Nair')

    def test_the_owner_s_name_appears_on_the_detail_view(self):
        crm_client = self.make_crm_client('Held lead', owner=self.agent)

        body = self.client.get(f'{self.CLIENTS_URL}/{crm_client.id}').json()

        self.assertEqual(body['owner_name'], 'Priya Nair')

    def test_an_unassigned_client_reports_a_null_name(self):
        self.make_crm_client('Nobody holds this')

        row = self.client.get(self.CLIENTS_URL).json()['results'][0]

        self.assertIn('owner_name', row)
        self.assertIsNone(row['owner_name'])

    def test_creating_a_client_with_an_owner_returns_the_name(self):
        response = self.client.post(
            self.CLIENTS_URL,
            {'name': 'Fresh lead', 'owner': self.agent.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['owner_name'], 'Priya Nair')

    def test_owner_name_cannot_be_written(self):
        """It is derived. A caller sending one is ignored, not obeyed."""
        other = self.make_agent('agent0002', 'Omar', 'Haddad')
        crm_client = self.make_crm_client('Held lead', owner=self.agent)

        response = self.client.patch(
            f'{self.CLIENTS_URL}/{crm_client.id}',
            {'owner_name': 'Somebody Else'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['owner_name'], 'Priya Nair')

        crm_client.refresh_from_db()
        self.assertEqual(crm_client.owner_id, self.agent.pk)
        self.assertNotEqual(crm_client.owner_id, other.pk)

    def test_filtering_by_owner_id_still_works(self):
        other = self.make_agent('agent0002', 'Omar', 'Haddad')
        self.make_crm_client('Priya lead', owner=self.agent)
        self.make_crm_client('Omar lead', owner=other)

        results = self.client.get(f'{self.CLIENTS_URL}?owner={self.agent.pk}').json()['results']

        self.assertEqual([row['name'] for row in results], ['Priya lead'])
        self.assertEqual(results[0]['owner_name'], 'Priya Nair')


class OwnerNameCostTests(ApiTestCase):
    """The join, not a query per row.

    Asserting that the count does not grow with the page, rather than pinning
    an absolute number — an absolute one breaks the first time anything
    unrelated adds a query, for a reason that has nothing to do with this.
    """

    def setUp(self):
        for number in range(1, 21):
            agent = self.make_agent(f'agent{number:04d}', f'First{number}', f'Last{number}')
            self.make_crm_client(f'Lead {number}', owner=agent)
        self.as_read()

    def queries_for(self, limit):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(f'{self.CLIENTS_URL}?limit={limit}')
            self.assertEqual(len(response.json()['results']), limit)
        return len(captured)

    def test_the_query_count_does_not_grow_with_the_page(self):
        self.assertEqual(self.queries_for(20), self.queries_for(1))


class EmbeddedTimelineTests(ApiTestCase):
    """The detail response carries a slice of the timeline, never all of it.

    A collection nested inside a record cannot be paged. The busiest client in
    the seeded database has 4,992 activities, which made one response 1,586 KB
    — fine for a database client, impossible for anything with a context
    window.
    """

    TOTAL = MAX_EMBEDDED_ACTIVITIES + 25

    def setUp(self):
        self.agent = self.make_agent('agent0001', 'Priya', 'Nair')
        self.crm_client = self.make_crm_client('Busy person', owner=self.agent)
        now = timezone.now()
        Activity.objects.bulk_create([
            Activity(
                client=self.crm_client,
                type=ActivityType.NOTE,
                title=f'Note {number}',
                occurred_at=now - timedelta(minutes=number),
            )
            for number in range(self.TOTAL)
        ])
        self.url = f'{self.CLIENTS_URL}/{self.crm_client.id}'
        self.as_read()

    def get(self, query=''):
        response = self.client.get(f'{self.url}{query}')
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_the_default_slice_is_bounded(self):
        body = self.get()

        self.assertEqual(len(body['activities']), DEFAULT_EMBEDDED_ACTIVITIES)

    def test_the_count_is_the_real_total_not_the_slice(self):
        """Otherwise a caller cannot tell a short timeline from a truncated
        one, which is the whole point of sending the number."""
        body = self.get()

        self.assertEqual(body['activity_count'], self.TOTAL)
        self.assertNotEqual(body['activity_count'], len(body['activities']))

    def test_the_slice_is_the_newest_entries(self):
        """A slice of an unordered queryset is an arbitrary twenty rows that
        look correct."""
        body = self.get()

        occurred = [row['occurred_at'] for row in body['activities']]

        self.assertEqual(occurred, sorted(occurred, reverse=True))
        self.assertEqual(body['activities'][0]['title'], 'Note 0')

    def test_newest_means_when_it_happened_not_when_it_was_typed(self):
        """A call logged this morning about last week belongs last week. The
        two orderings agree on tidily-built data, which is exactly why a test
        built only from tidy data would not notice them diverging."""
        Activity.objects.create(
            client=self.crm_client,
            type=ActivityType.PHONE_CALL,
            title='Backdated call',
            occurred_at=timezone.now() - timedelta(days=7),
        )

        titles = [row['title'] for row in self.get()['activities']]

        self.assertNotIn('Backdated call', titles)

    def test_one_client_never_sees_another_s_timeline(self):
        other = self.make_crm_client('Somebody else', owner=self.agent)
        Activity.objects.create(
            client=other,
            type=ActivityType.NOTE,
            title='Not yours',
            occurred_at=timezone.now(),
        )

        body = self.get()

        self.assertNotIn('Not yours', [row['title'] for row in body['activities']])
        self.assertEqual(body['activity_count'], self.TOTAL)

    def test_a_short_timeline_comes_back_whole(self):
        quiet = self.make_crm_client('Three things', owner=self.agent)
        for number in range(3):
            Activity.objects.create(
                client=quiet,
                type=ActivityType.NOTE,
                occurred_at=timezone.now() - timedelta(minutes=number),
            )

        body = self.client.get(f'{self.CLIENTS_URL}/{quiet.id}').json()

        self.assertEqual(len(body['activities']), 3)
        self.assertEqual(body['activity_count'], 3)

    def test_exactly_the_default_comes_back_whole_and_unhinted(self):
        """No paging affordance here by design: the response says nothing
        about a next page, because the full timeline has its own endpoint."""
        exact = self.make_crm_client('Exactly twenty', owner=self.agent)
        for number in range(DEFAULT_EMBEDDED_ACTIVITIES):
            Activity.objects.create(
                client=exact,
                type=ActivityType.NOTE,
                occurred_at=timezone.now() - timedelta(minutes=number),
            )

        body = self.client.get(f'{self.CLIENTS_URL}/{exact.id}').json()

        self.assertEqual(len(body['activities']), DEFAULT_EMBEDDED_ACTIVITIES)
        self.assertEqual(body['activity_count'], DEFAULT_EMBEDDED_ACTIVITIES)
        self.assertNotIn('next', body)
        self.assertNotIn('next_cursor', body)

    def test_the_count_follows_what_is_actually_there(self):
        before = self.get()['activity_count']

        Activity.objects.create(
            client=self.crm_client,
            type=ActivityType.NOTE,
            occurred_at=timezone.now(),
        )

        self.assertEqual(self.get()['activity_count'], before + 1)

    def test_a_caller_may_ask_for_more(self):
        body = self.get('?activities=50')

        self.assertEqual(len(body['activities']), 50)

    def test_asking_for_one_gets_the_most_recent(self):
        body = self.get('?activities=1')

        self.assertEqual(len(body['activities']), 1)
        self.assertEqual(body['activities'][0]['title'], 'Note 0')

    def test_an_empty_parameter_means_unspecified(self):
        body = self.get('?activities=')

        self.assertEqual(len(body['activities']), DEFAULT_EMBEDDED_ACTIVITIES)

    def test_asking_for_none_returns_the_record_alone(self):
        body = self.get('?activities=0')

        self.assertEqual(body['activities'], [])
        self.assertEqual(body['activity_count'], self.TOTAL)
        self.assertEqual(body['name'], 'Busy person')

    def test_asking_for_too_many_is_reduced_rather_than_refused(self):
        body = self.get(f'?activities={self.TOTAL * 10}')

        self.assertEqual(len(body['activities']), MAX_EMBEDDED_ACTIVITIES)

    def test_a_negative_number_is_treated_as_none(self):
        self.assertEqual(self.get('?activities=-5')['activities'], [])

    def test_a_value_that_is_not_a_number_is_refused(self):
        response = self.client.get(f'{self.url}?activities=lots')

        self.assertEqual(response.status_code, 400)
        self.assertIn('whole number', response.json()['activities'])

    def test_a_client_with_no_history_reads_as_empty_not_missing(self):
        quiet = self.make_crm_client('Nothing yet', owner=self.agent)

        body = self.client.get(f'{self.CLIENTS_URL}/{quiet.id}').json()

        self.assertEqual(body['activities'], [])
        self.assertEqual(body['activity_count'], 0)

    def test_the_list_endpoint_carries_no_timeline_at_all(self):
        row = self.client.get(self.CLIENTS_URL).json()['results'][0]

        self.assertNotIn('activities', row)
        self.assertNotIn('activity_count', row)

    def test_the_parameter_is_ignored_by_the_list_endpoint(self):
        row = self.client.get(f'{self.CLIENTS_URL}?activities=5').json()['results'][0]

        self.assertNotIn('activities', row)

    def test_the_parameter_does_not_reach_the_activities_endpoint(self):
        """/v1/activities pages by cursor and keeps its own rules."""
        response = self.client.get(
            f'{self.ACTIVITIES_URL}?client={self.crm_client.id}&activities=5'
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIn('next', body)
        self.assertNotEqual(len(body['results']), 5)


class TimelineLimitReachesPostgresTests(ApiTestCase):
    """The bound has to be in the SQL.

    Slicing a prefetched relation in Python returns twenty rows after fetching
    all of them: it fixes the response and leaves the cost, which is this fix
    looking finished without being it.
    """

    def setUp(self):
        self.crm_client = self.make_crm_client('Busy person')
        now = timezone.now()
        Activity.objects.bulk_create([
            Activity(
                client=self.crm_client,
                type=ActivityType.NOTE,
                occurred_at=now - timedelta(minutes=number),
            )
            for number in range(200)
        ])
        self.as_read()

    def timeline_sql(self, query=''):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(f'{self.CLIENTS_URL}/{self.crm_client.id}{query}')
            self.assertEqual(response.status_code, 200)
        self.queries = captured.captured_queries
        return next(
            q['sql'] for q in self.queries
            if 'crm_activity' in q['sql'] and 'COUNT' not in q['sql'].upper()
        )

    def test_the_limit_is_in_the_query(self):
        self.assertIn(f'LIMIT {DEFAULT_EMBEDDED_ACTIVITIES}', self.timeline_sql())

    def test_a_requested_limit_reaches_the_query(self):
        self.assertIn('LIMIT 7', self.timeline_sql('?activities=7'))

    def test_the_total_is_counted_in_postgres_not_in_python(self):
        """len() of a loaded list would be correct, and would also mean
        loading every row — the cost this sub-phase exists to remove."""
        self.timeline_sql()

        counting = [
            q['sql'] for q in self.queries
            if 'crm_activity' in q['sql'] and 'COUNT' in q['sql'].upper()
        ]

        self.assertEqual(len(counting), 1)
        self.assertNotIn('LIMIT', counting[0].upper())

    def test_the_cost_does_not_grow_with_the_size_of_the_timeline(self):
        """Compared against a quiet client rather than pinned to a number: an
        absolute count breaks the first time anything unrelated adds a query,
        and the property that matters is that history is free."""
        self.timeline_sql()
        busy = len(self.queries)

        quiet = self.make_crm_client('Nothing yet')
        with CaptureQueriesContext(connection) as captured:
            self.client.get(f'{self.CLIENTS_URL}/{quiet.id}')

        self.assertEqual(busy, len(captured.captured_queries))


class SearchBoxTests(ApiTestCase):
    """`?q=` — one box across name, phone and email.

    A million clients drawn from a finite pool of names means a name is not
    an identifier: 277 of them are called Priya Nair. The phone number is what
    tells two of them apart, which is why a search that reads only names is
    not a search.
    """

    def setUp(self):
        self.target = self.make_crm_client(
            'Laura Volkov',
            email='laura.volkov780793@example.com',
            phone='+971564461617',
        )
        self.namesake = self.make_crm_client(
            'Laura Volkov',
            email='laura.volkov112233@example.com',
            phone='+971500000001',
        )
        self.stranger = self.make_crm_client(
            'Omar Haddad',
            email='omar.haddad445566@example.com',
            phone='+971586780793',
        )
        self.as_read()

    def found(self, query):
        response = self.client.get(f'{self.CLIENTS_URL}?q={quote(query)}')
        self.assertEqual(response.status_code, 200)
        return {row['phone'] for row in response.json()['results']}

    def test_a_name_finds_everybody_of_that_name(self):
        self.assertEqual(
            self.found('Laura Volkov'),
            {self.target.phone, self.namesake.phone},
        )

    def test_an_email_finds_exactly_one(self):
        self.assertEqual(self.found(self.target.email), {self.target.phone})

    def test_a_phone_number_finds_one_however_it_is_typed(self):
        """Stored as E.164, typed as whatever was to hand."""
        for typed in (
            '+971564461617',
            '0564461617',
            '564461617',
            '056 446 1617',
            '+971 56 446 1617',
            '056-446-1617',
        ):
            with self.subTest(typed=typed):
                self.assertEqual(self.found(typed), {self.target.phone})

    def test_an_email_is_not_read_as_a_phone_number(self):
        """The address carries a run of digits too. Matching on those found
        two strangers whose numbers happened to end the same way — which is
        how this was caught, by searching for a real address and getting
        three people back."""
        self.assertNotIn(self.stranger.phone, self.found(self.target.email))

    def test_a_digit_run_too_short_to_be_a_number_is_not_treated_as_one(self):
        self.assertEqual(self.found('12345'), set())

    def test_an_empty_search_filters_nothing(self):
        self.assertEqual(len(self.found('')), 3)

    def test_the_precise_name_filter_still_exists(self):
        response = self.client.get(f'{self.CLIENTS_URL}?name=Omar')

        phones = {row['phone'] for row in response.json()['results']}

        self.assertEqual(phones, {self.stranger.phone})

    def test_nobody_matching_is_an_empty_list_not_an_error(self):
        response = self.client.get(f'{self.CLIENTS_URL}?q=nobodyatall')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['results'], [])
