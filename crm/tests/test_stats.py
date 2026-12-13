"""/v1/stats — counts rather than rows, and the arithmetic that has to hold."""

from datetime import timedelta

from django.utils import timezone

from crm.constants import STATS_DEFAULT_WINDOW_DAYS
from crm.models import Client
from crm.tests.base import ApiTestCase


class StatsWindowTests(ApiTestCase):
    """Arrivals are counted inside a window. The backlog ignores it."""

    def setUp(self):
        self.agent = self.make_agent('agent0001', 'Priya', 'Nair')
        self.as_read()

    def created_at(self, crm_client, when):
        """created_at is stamped on save, so a test that needs history sets it."""
        Client.objects.filter(pk=crm_client.pk).update(created_at=when)

    def stats(self, query=''):
        response = self.client.get(f'{self.STATS_URL}{query}')
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_the_default_window_is_seven_days_and_is_echoed_back(self):
        body = self.stats()

        since = timezone.datetime.fromisoformat(body['since'].replace('Z', '+00:00'))
        expected = timezone.now() - timedelta(days=STATS_DEFAULT_WINDOW_DAYS)

        self.assertAlmostEqual(since.timestamp(), expected.timestamp(), delta=60)

    def test_a_given_since_comes_back_unchanged(self):
        body = self.stats('?since=2026-01-02T03:04:05Z')

        self.assertEqual(body['since'], '2026-01-02T03:04:05Z')

    def test_a_client_inside_the_window_is_an_arrival(self):
        self.make_crm_client('Recent', owner=self.agent)

        self.assertEqual(self.stats()['arrived_in_window'], 1)

    def test_a_client_older_than_the_window_is_not_an_arrival(self):
        old = self.make_crm_client('Ancient', owner=self.agent)
        self.created_at(old, timezone.now() - timedelta(days=90))

        self.assertEqual(self.stats()['arrived_in_window'], 0)

    def test_an_old_uncontacted_client_is_still_in_the_backlog(self):
        """The backlog is a state, not a period. A year-old uncontacted lead
        is exactly the thing somebody needs to be told about."""
        old = self.make_crm_client('Ancient', owner=self.agent, uncontacted=True)
        self.created_at(old, timezone.now() - timedelta(days=365))

        body = self.stats()

        self.assertEqual(body['arrived_in_window'], 0)
        self.assertEqual(body['uncontacted_now'], 1)

    def test_a_contacted_arrival_counts_as_an_arrival_only(self):
        self.make_crm_client('Recent and handled', owner=self.agent, uncontacted=False)

        body = self.stats()

        self.assertEqual(body['arrived_in_window'], 1)
        self.assertEqual(body['uncontacted_now'], 0)

    def test_a_future_window_has_no_arrivals_but_keeps_the_backlog(self):
        self.make_crm_client('Recent', owner=self.agent, uncontacted=True)
        ahead = (timezone.now() + timedelta(days=7)).isoformat().replace('+00:00', 'Z')

        body = self.stats(f'?since={ahead}')

        self.assertEqual(body['arrived_in_window'], 0)
        self.assertEqual(body['uncontacted_now'], 1)

    def test_a_malformed_since_is_refused(self):
        for value in ('yesterday', '2026-13-45', 'null'):
            with self.subTest(value=value):
                response = self.client.get(f'{self.STATS_URL}?since={value}')
                self.assertEqual(response.status_code, 400)

    def test_every_response_says_when_it_was_generated(self):
        self.assertIn('generated_at', self.stats())

    def test_activities_are_not_counted_anywhere(self):
        """Deliberately cut: that is what /v1/activities is for."""
        body = self.stats()

        self.assertNotIn('activity', str(body).lower())


class StatsBreakdownTests(ApiTestCase):
    """The breakdowns have to add up to the totals printed beside them."""

    def setUp(self):
        self.priya = self.make_agent('agent0001', 'Priya', 'Nair')
        self.omar = self.make_agent('agent0002', 'Omar', 'Haddad')
        self.idle = self.make_agent('agent0003', 'Idle', 'Hands')
        self.as_read()

    def stats(self):
        return self.client.get(self.STATS_URL).json()

    def by_agent_named(self, body, name):
        return next(row for row in body['by_agent'] if row['name'] == name)

    def test_an_agent_holding_nothing_still_appears_with_zeros(self):
        self.make_crm_client('Priya lead', owner=self.priya, uncontacted=True)

        row = self.by_agent_named(self.stats(), 'Idle Hands')

        self.assertEqual(row['arrived_in_window'], 0)
        self.assertEqual(row['uncontacted_now'], 0)

    def test_every_agent_appears_with_no_top_n_cut(self):
        body = self.stats()

        listed = {row['name'] for row in body['by_agent']}

        self.assertEqual(listed, {'Priya Nair', 'Omar Haddad', 'Idle Hands'})

    def test_agents_are_returned_in_username_order(self):
        names = [row['name'] for row in self.stats()['by_agent']]

        self.assertEqual(names, ['Priya Nair', 'Omar Haddad', 'Idle Hands'])

    def test_an_unassigned_client_lands_in_unassigned(self):
        self.make_crm_client('Nobody holds this', uncontacted=True)

        body = self.stats()

        self.assertEqual(body['unassigned']['uncontacted_now'], 1)
        self.assertEqual(sum(row['uncontacted_now'] for row in body['by_agent']), 0)

    def test_a_client_owned_outside_the_group_still_appears(self):
        """The arithmetic case. A user who is not in the Agents group can
        still own a client — through admin, or by being removed from the
        group afterwards. Listing only group members counted that client in
        the headline and showed it in neither breakdown."""
        outsider = self.make_agent('zz_outsider', 'Dana', 'Outsider', in_group=False)
        self.make_crm_client('Held by an outsider', owner=outsider, uncontacted=True)

        body = self.stats()

        self.assertEqual(self.by_agent_named(body, 'Dana Outsider')['uncontacted_now'], 1)
        self.assertEqual(body['unassigned']['uncontacted_now'], 0)

    def test_the_breakdowns_reconcile_with_the_totals(self):
        outsider = self.make_agent('zz_outsider', 'Dana', 'Outsider', in_group=False)
        self.make_crm_client('A', owner=self.priya, uncontacted=True)
        self.make_crm_client('B', owner=self.omar, uncontacted=True)
        self.make_crm_client('C', owner=outsider, uncontacted=True)
        self.make_crm_client('D', uncontacted=True)
        self.make_crm_client('E', owner=self.priya, uncontacted=False)

        body = self.stats()

        for metric in ('arrived_in_window', 'uncontacted_now'):
            with self.subTest(metric=metric):
                counted = sum(row[metric] for row in body['by_agent'])
                counted += body['unassigned'][metric]
                self.assertEqual(counted, body[metric])

    def test_sources_count_arrivals_only_and_lead_with_the_biggest(self):
        for _ in range(3):
            self.make_crm_client('Bayut lead', source='bayut', uncontacted=True)
        self.make_crm_client('Website lead', source='website')

        body = self.stats()

        self.assertEqual(
            body['by_source'],
            [
                {'source': 'bayut', 'arrived_in_window': 3},
                {'source': 'website', 'arrived_in_window': 1},
            ],
        )
        self.assertEqual(sum(r['arrived_in_window'] for r in body['by_source']),
                         body['arrived_in_window'])

    def test_a_client_with_no_source_is_not_dropped_from_the_sum(self):
        """A client typed in by hand, or created over the API, has no source.
        It is still an arrival, so it has to show up somewhere."""
        self.make_crm_client('Walk-in')
        self.make_crm_client('Bayut lead', source='bayut')

        body = self.stats()

        self.assertEqual(sum(r['arrived_in_window'] for r in body['by_source']),
                         body['arrived_in_window'])
        self.assertIn('', [row['source'] for row in body['by_source']])
