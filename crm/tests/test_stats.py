"""/v1/stats — counts rather than rows, and the arithmetic that has to hold."""

from datetime import timedelta
from urllib.parse import quote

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
            [(r['source'], r['arrived_in_window']) for r in body['by_source']],
            [('bayut', 3), ('website', 1)],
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


class WindowedBacklogTests(ApiTestCase):
    """The overlap of the other two, and the only one that says whether the
    agency is keeping up.

    It cannot be derived from them: the standing backlog is full of old leads
    and the arrivals are full of ones answered immediately. An agent asked for
    this, could not get it from the API, and counted it in Postgres instead.
    """

    def setUp(self):
        self.priya = self.make_agent('agent0001', 'Farah', 'Wehbe')
        self.as_read()

    def aged(self, crm_client, days):
        Client.objects.filter(pk=crm_client.pk).update(
            created_at=timezone.now() - timedelta(days=days)
        )

    def stats(self, query=''):
        response = self.client.get(f'{self.STATS_URL}{query}')
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_only_the_overlap_is_counted(self):
        self.make_crm_client('New and waiting', owner=self.priya, uncontacted=True)

        self.make_crm_client('New and answered', owner=self.priya, uncontacted=False)

        old = self.make_crm_client('Old and waiting', owner=self.priya, uncontacted=True)
        self.aged(old, 90)

        body = self.stats()

        self.assertEqual(body['arrived_in_window'], 2)
        self.assertEqual(body['uncontacted_in_window'], 1)
        self.assertEqual(body['uncontacted_now'], 2)

    def test_it_cannot_be_reached_by_subtracting(self):
        """The arithmetic a caller would otherwise invent gives the wrong
        answer, which is the reason the figure has to be sent."""
        for _ in range(3):
            self.make_crm_client(
                'New and answered', owner=self.priya, uncontacted=False
            )
        old = self.make_crm_client('Old and waiting', owner=self.priya, uncontacted=True)
        self.aged(old, 200)

        body = self.stats()

        self.assertEqual(body['uncontacted_in_window'], 0)
        self.assertNotEqual(
            body['uncontacted_in_window'],
            body['uncontacted_now'] - body['arrived_in_window'],
        )

    def test_the_agents_add_up_to_the_total(self):
        other = self.make_agent('agent0002', 'Imran', 'Bitar')
        self.make_crm_client('A', owner=self.priya, uncontacted=True)
        self.make_crm_client('B', owner=other, uncontacted=True)
        self.make_crm_client('C', uncontacted=True)

        body = self.stats()

        counted = sum(row['uncontacted_in_window'] for row in body['by_agent'])
        counted += body['unassigned']['uncontacted_in_window']

        self.assertEqual(counted, body['uncontacted_in_window'])

    def test_unassigned_carries_it_too(self):
        self.make_crm_client('Nobody holds this', uncontacted=True)

        body = self.stats()

        self.assertEqual(body['unassigned']['uncontacted_in_window'], 1)

    def test_every_source_carries_it(self):
        for _ in range(3):
            self.make_crm_client('Waiting', source='bayut', uncontacted=True)
        self.make_crm_client('Answered', source='bayut', uncontacted=False)

        row = next(r for r in self.stats()['by_source'] if r['source'] == 'bayut')

        self.assertEqual(row['arrived_in_window'], 4)
        self.assertEqual(row['uncontacted_in_window'], 3)

    def test_a_source_s_figure_is_bounded_by_its_own_arrivals(self):
        """Written like the other two, this would report each source's whole
        standing backlog — plausible-looking, and answering a question nobody
        asked."""
        old = self.make_crm_client('Old and waiting', source='bayut', uncontacted=True)
        self.aged(old, 120)
        self.make_crm_client('New and answered', source='bayut', uncontacted=False)

        row = next(r for r in self.stats()['by_source'] if r['source'] == 'bayut')

        self.assertEqual(row['arrived_in_window'], 1)
        self.assertEqual(row['uncontacted_in_window'], 0)

    def test_the_sources_add_up_to_the_total(self):
        self.make_crm_client('A', source='bayut', uncontacted=True)
        self.make_crm_client('B', source='website', uncontacted=True)
        self.make_crm_client('C', source='', uncontacted=True)

        body = self.stats()
        counted = sum(row['uncontacted_in_window'] for row in body['by_source'])

        self.assertEqual(counted, body['uncontacted_in_window'])

    def test_the_window_moves_it(self):
        old = self.make_crm_client('Old and waiting', owner=self.priya, uncontacted=True)
        self.aged(old, 30)

        self.assertEqual(self.stats()['uncontacted_in_window'], 0)
        self.assertEqual(
            self.stats('?since=2020-01-01T00:00:00Z')['uncontacted_in_window'], 1
        )

    def test_the_standing_backlog_ignores_the_window(self):
        old = self.make_crm_client('Old and waiting', owner=self.priya, uncontacted=True)
        self.aged(old, 30)

        for query in ('', '?since=2020-01-01T00:00:00Z'):
            with self.subTest(query=query):
                self.assertEqual(self.stats(query)['uncontacted_now'], 1)


class WindowUpperBoundTests(ApiTestCase):
    """`until` — because a lead that arrived minutes ago is not yet ignored.

    Without it every response rate counts leads nobody has had a chance to
    answer, so everyone looks worse by roughly the same amount. Fair for a
    total, unfair for a comparison.
    """

    def setUp(self):
        self.agent = self.make_agent('agent0001', 'Farah', 'Wehbe')
        self.as_read()

    def aged(self, crm_client, **offset):
        Client.objects.filter(pk=crm_client.pk).update(
            created_at=timezone.now() - timedelta(**offset)
        )

    def stats(self, query=''):
        response = self.client.get(f'{self.STATS_URL}{query}')
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def moment(self, **offset):
        """A timestamp safe to put in a query string.

        `isoformat()` ends in +00:00, and a bare plus in a query string is a
        space — so the unencoded version fails to parse and the endpoint
        answers 400 for a reason that has nothing to do with what is
        being tested.
        """
        return quote((timezone.now() - timedelta(**offset)).isoformat())

    def test_arrivals_after_it_are_excluded(self):
        older = self.make_crm_client('Three days ago', owner=self.agent)
        self.aged(older, days=3)
        self.make_crm_client('Just now', owner=self.agent)

        bounded = self.stats(
            f'?since=2020-01-01T00:00:00Z&until={self.moment(days=1)}'
        )

        self.assertEqual(bounded['arrived_in_window'], 1)

    def test_the_backlog_figure_ignores_it(self):
        """`uncontacted_now` is the standing pile and answers a question the
        window has nothing to do with."""
        recent = self.make_crm_client('Just now', owner=self.agent, uncontacted=True)
        self.assertTrue(recent.uncontacted)

        bounded = self.stats(f'?until={self.moment(days=1)}')

        self.assertEqual(bounded['arrived_in_window'], 0)
        self.assertEqual(bounded['uncontacted_now'], 1)

    def test_it_narrows_the_windowed_backlog_too(self):
        older = self.make_crm_client('Three days ago', owner=self.agent, uncontacted=True)
        self.aged(older, days=3)
        self.make_crm_client('Just now', owner=self.agent, uncontacted=True)

        wide = self.stats('?since=2020-01-01T00:00:00Z')
        bounded = self.stats(
            f'?since=2020-01-01T00:00:00Z&until={self.moment(days=1)}'
        )

        self.assertEqual(wide['uncontacted_in_window'], 2)
        self.assertEqual(bounded['uncontacted_in_window'], 1)

    def test_it_is_echoed_back(self):
        bounded = self.stats('?until=2026-12-12T00:00:00Z')

        self.assertEqual(bounded['until'], '2026-12-12T00:00:00Z')

    def test_leaving_it_out_leaves_the_window_open(self):
        self.assertIsNone(self.stats()['until'])

    def test_an_empty_value_means_unspecified(self):
        self.assertIsNone(self.stats('?until=')['until'])

    def test_a_malformed_value_is_refused(self):
        response = self.client.get(f'{self.STATS_URL}?until=tomorrow')

        self.assertEqual(response.status_code, 400)

    def test_the_breakdowns_respect_it(self):
        older = self.make_crm_client(
            'Three days ago', owner=self.agent, source='bayut', uncontacted=True
        )
        self.aged(older, days=3)
        self.make_crm_client(
            'Just now', owner=self.agent, source='bayut', uncontacted=True
        )

        bounded = self.stats(
            f'?since=2020-01-01T00:00:00Z&until={self.moment(days=1)}'
        )

        agent = next(r for r in bounded['by_agent'] if r['name'] == 'Farah Wehbe')
        source = next(r for r in bounded['by_source'] if r['source'] == 'bayut')

        self.assertEqual(agent['uncontacted_in_window'], 1)
        self.assertEqual(source['uncontacted_in_window'], 1)
