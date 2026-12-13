"""get_stats — counts, and how many of them to send."""

from mcp import Client

from mcp_server.constants import DEFAULT_AGENT_BREAKDOWN
from mcp_server.tests.base import MockCrmTestCase


def mcp_server():
    from mcp_server.server import mcp

    return mcp


def an_agent(name, uncontacted, arrived=0, waiting=0, pk=1):
    return {
        'id': pk,
        'name': name,
        'arrived_in_window': arrived,
        'uncontacted_in_window': waiting,
        'uncontacted_now': uncontacted,
    }


def stats(by_agent):
    return {
        'since': '2026-12-06T00:00:00Z',
        'until': None,
        'generated_at': '2026-12-13T00:00:00Z',
        'arrived_in_window': 8768,
        'uncontacted_in_window': 2810,
        'uncontacted_now': 19934,
        'by_agent': by_agent,
        'unassigned': {
            'arrived_in_window': 0, 'uncontacted_in_window': 0, 'uncontacted_now': 0,
        },
        'by_source': [{
            'source': 'bayut', 'arrived_in_window': 3020, 'uncontacted_in_window': 976,
        }],
    }


MANY = [an_agent(f'Agent {n:03}', uncontacted=n, pk=n) for n in range(1, 31)]


class GetStatsTests(MockCrmTestCase):
    """The busiest few, and totals that are always complete."""

    async def call(self, **arguments):
        async with Client(mcp_server()) as client:
            result = await client.call_tool('get_stats', arguments)
        self.assertFalse(result.is_error, getattr(result.content[0], 'text', ''))
        return result.structured_content

    async def test_the_window_reaches_the_crm(self):
        self.serve_json(stats(MANY))

        await self.call(since='2026-12-01T00:00:00Z')

        self.assertEqual(self.last_query['since'], '2026-12-01T00:00:00Z')

    async def test_no_window_means_the_crm_chooses(self):
        """The default lives in one place. A tool that reimplements it gives
        the rule a second home, and eventually one of them is wrong."""
        self.serve_json(stats(MANY))

        await self.call()

        self.assertNotIn('since', self.last_query)

    async def test_an_upper_bound_reaches_the_crm(self):
        """Without one, every response rate counts leads that arrived minutes
        ago and have not had a chance to be answered."""
        self.serve_json(stats(MANY))

        await self.call(since='2026-12-01T00:00:00Z', until='2026-12-12T00:00:00Z')

        self.assertEqual(self.last_query['since'], '2026-12-01T00:00:00Z')
        self.assertEqual(self.last_query['until'], '2026-12-12T00:00:00Z')

    async def test_no_upper_bound_is_not_sent(self):
        self.serve_json(stats(MANY))

        await self.call(since='2026-12-01T00:00:00Z')

        self.assertNotIn('until', self.last_query)

    async def test_the_backlog_ranking_is_the_default(self):
        self.serve_json(stats([
            an_agent('Busy Pile', uncontacted=100, waiting=1, pk=1),
            an_agent('Busy Week', uncontacted=10, waiting=50, pk=2),
        ]))

        body = await self.call()

        self.assertEqual(body['by_agent'][0]['name'], 'Busy Pile')

    async def test_ranking_by_window_finds_different_people(self):
        """An agent handed far more leads than anyone else tops the backlog
        while answering a normal share. The two questions are not the same
        question."""
        self.serve_json(stats([
            an_agent('Busy Pile', uncontacted=100, waiting=1, pk=1),
            an_agent('Busy Week', uncontacted=10, waiting=50, pk=2),
        ]))

        body = await self.call(rank_by='window')

        self.assertEqual(body['by_agent'][0]['name'], 'Busy Week')

    async def test_the_resolved_window_comes_back(self):
        self.serve_json(stats(MANY))

        body = await self.call()

        self.assertEqual(body['since'], '2026-12-06T00:00:00Z')
        self.assertEqual(body['generated_at'], '2026-12-13T00:00:00Z')

    async def test_agents_arrive_busiest_first(self):
        self.serve_json(stats(MANY))

        body = await self.call()

        counts = [agent['uncontacted_now'] for agent in body['by_agent']]
        self.assertEqual(counts, sorted(counts, reverse=True))
        self.assertEqual(body['by_agent'][0]['uncontacted_now'], 30)

    async def test_the_list_is_cut_to_the_default(self):
        self.serve_json(stats(MANY))

        body = await self.call()

        self.assertEqual(len(body['by_agent']), DEFAULT_AGENT_BREAKDOWN)

    async def test_the_response_admits_what_it_left_out(self):
        """So a short list is never mistaken for the whole agency — which is
        the only reason truncating here does not break 5.2's arithmetic."""
        self.serve_json(stats(MANY))

        body = await self.call()

        self.assertEqual(body['agents_shown'], DEFAULT_AGENT_BREAKDOWN)
        self.assertEqual(body['agents_total'], len(MANY))

    async def test_asking_for_more_gets_more(self):
        self.serve_json(stats(MANY))

        body = await self.call(agents=25)

        self.assertEqual(len(body['by_agent']), 25)
        self.assertEqual(body['agents_total'], len(MANY))

    async def test_asking_for_everyone_gets_everyone(self):
        self.serve_json(stats(MANY))

        body = await self.call(agents=500)

        self.assertEqual(len(body['by_agent']), len(MANY))
        self.assertEqual(body['agents_shown'], len(MANY))

    async def test_asking_for_none_still_reports_the_totals(self):
        self.serve_json(stats(MANY))

        body = await self.call(agents=0)

        self.assertEqual(body['by_agent'], [])
        self.assertEqual(body['agents_total'], len(MANY))
        self.assertEqual(body['uncontacted_now'], 19934)

    async def test_the_windowed_backlog_survives_forwarding(self):
        """The figure that sent an agent to Postgres rather than go without
        it. Nothing in the tool should drop it on the way through."""
        self.serve_json(stats(MANY))

        body = await self.call()

        self.assertEqual(body['uncontacted_in_window'], 2810)
        self.assertIn('uncontacted_in_window', body['by_agent'][0])

    async def test_the_headline_figures_are_never_touched(self):
        self.serve_json(stats(MANY))

        body = await self.call()

        self.assertEqual(body['arrived_in_window'], 8768)
        self.assertEqual(body['uncontacted_in_window'], 2810)
        self.assertEqual(body['uncontacted_now'], 19934)
        self.assertEqual(body['unassigned']['uncontacted_in_window'], 0)
        self.assertEqual(body['by_source'][0]['uncontacted_in_window'], 976)

    async def test_agents_holding_the_same_number_keep_a_stable_order(self):
        """Otherwise the same question answered twice lists them differently,
        for no reason a reader could see."""
        tied = [
            an_agent('Zaid Bitar', uncontacted=5, pk=1),
            an_agent('Adel Khoury', uncontacted=5, pk=2),
            an_agent('Mona Rizk', uncontacted=5, pk=3),
        ]
        self.serve_json(stats(tied))

        first = await self.call()
        self.serve_json(stats(list(reversed(tied))))
        second = await self.call()

        self.assertEqual(
            [a['name'] for a in first['by_agent']],
            [a['name'] for a in second['by_agent']],
        )
        self.assertEqual(first['by_agent'][0]['name'], 'Adel Khoury')

    async def test_an_agency_smaller_than_the_default_is_not_padded(self):
        self.serve_json(stats(MANY[:3]))

        body = await self.call()

        self.assertEqual(len(body['by_agent']), 3)
        self.assertEqual(body['agents_total'], 3)


class ToolDescriptionTests(MockCrmTestCase):
    """What the model is told before it decides which tool to reach for."""

    async def description(self):
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()
        text = next(
            t.description or '' for t in listed.tools if t.name == 'get_stats'
        )
        return ' '.join(text.split()).lower()

    async def test_it_sends_which_ones_questions_elsewhere(self):
        """A model asked for a count should not page a lead inbox and count
        the rows, which is the work this endpoint exists to avoid."""
        description = await self.description()

        self.assertIn('list_clients', description)
        self.assertIn('how many', description)

    async def test_it_separates_all_three_kinds_of_number(self):
        """A model that confuses the windowed backlog with the standing one
        reports 2,810 as 19,934 and sounds certain."""
        description = await self.description()

        for figure in ('arrived_in_window', 'uncontacted_in_window', 'uncontacted_now'):
            with self.subTest(figure=figure):
                self.assertIn(figure, description)

        self.assertIn('ignores the window', description)
        self.assertIn('not derivable', description)

    async def test_it_says_the_agent_list_is_partial_and_how_to_widen_it(self):
        description = await self.description()

        self.assertIn('raise it', description)
        self.assertIn('set it high to get everyone', description)

    async def test_it_explains_what_the_two_rankings_answer(self):
        description = await self.description()

        self.assertIn('furthest behind overall', description)
        self.assertIn('dropping the work coming in now', description)

    async def test_it_explains_why_an_upper_bound_exists(self):
        description = await self.description()

        self.assertIn('fair for a total, unfair for a rate', description)

    async def test_nothing_is_required(self):
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()

        tool = next(t for t in listed.tools if t.name == 'get_stats')

        self.assertEqual(tool.input_schema.get('required', []), [])
