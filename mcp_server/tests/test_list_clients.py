"""list_clients — the first tool that reaches the CRM."""

from mcp import Client

from mcp_server.constants import MAX_PAGE_SIZE
from mcp_server.server import mcp
from mcp_server.tests.base import A_CLIENT, MockCrmTestCase


class ListClientsTests(MockCrmTestCase):
    """Called the way a host calls it, over an in-memory connection."""

    async def call(self, **arguments):
        async with Client(mcp) as client:
            result = await client.call_tool('list_clients', arguments)
        self.assertFalse(result.is_error, getattr(result.content[0], 'text', ''))
        return result.structured_content

    async def test_no_filters_asks_for_no_filters(self):
        self.serve_page()

        await self.call()

        self.assertEqual(set(self.last_query), {'limit'})

    async def test_each_filter_reaches_the_api_under_its_own_name(self):
        self.serve_page()

        await self.call(
            uncontacted=True,
            source='bayut',
            owner_id=57,
            since='2026-12-01T00:00:00Z',
        )

        self.assertEqual(self.last_query['uncontacted'], 'true')
        self.assertEqual(self.last_query['source'], 'bayut')
        self.assertEqual(self.last_query['owner'], '57')
        self.assertEqual(self.last_query['created_after'], '2026-12-01T00:00:00Z')

    async def test_a_date_range_reaches_both_ends_of_the_filter(self):
        """Without an upper bound, "leads from the 1st" cannot be asked in one
        call — and a model that wants the answer will go around the tool to
        get it."""
        self.serve_page()

        await self.call(since='2026-12-01T00:00:00Z', until='2026-12-02T00:00:00Z')

        self.assertEqual(self.last_query['created_after'], '2026-12-01T00:00:00Z')
        self.assertEqual(self.last_query['created_before'], '2026-12-02T00:00:00Z')

    async def test_uncontacted_false_is_sent_rather_than_dropped(self):
        """False is a filter, not an absence. Dropping it would silently
        return contacted and uncontacted clients together."""
        self.serve_page()

        await self.call(uncontacted=False)

        self.assertEqual(self.last_query['uncontacted'], 'false')

    async def test_records_are_handed_back_unchanged(self):
        """The tool does not know what the question was, so it does not get
        to decide which fields mattered."""
        self.serve_page()

        body = await self.call()

        self.assertEqual(body['clients'], [A_CLIENT])
        self.assertEqual(len(body['clients'][0]), len(A_CLIENT))

    async def test_a_further_page_is_announced_as_a_token(self):
        self.serve_page(next_url='http://web:8000/v1/clients?cursor=cD0yMDI2&limit=20')

        body = await self.call()

        self.assertEqual(body['next_cursor'], 'cD0yMDI2')
        self.assertNotIn('web:8000', str(body['next_cursor']))

    async def test_the_last_page_announces_nothing_further(self):
        self.serve_page(next_url=None)

        self.assertIsNone((await self.call())['next_cursor'])

    async def test_a_cursor_is_passed_back_to_continue(self):
        self.serve_page()

        await self.call(cursor='cD0yMDI2')

        self.assertEqual(self.last_query['cursor'], 'cD0yMDI2')

    async def test_a_limit_above_the_ceiling_is_reduced(self):
        self.serve_page()

        await self.call(limit=5000)

        self.assertEqual(self.last_query['limit'], str(MAX_PAGE_SIZE))

    async def test_a_nonsense_limit_still_asks_for_one_row(self):
        self.serve_page()

        await self.call(limit=0)

        self.assertEqual(self.last_query['limit'], '1')

    async def test_an_empty_crm_is_an_empty_list_not_an_error(self):
        self.serve_page(results=[])

        body = await self.call()

        self.assertEqual(body['clients'], [])
        self.assertIsNone(body['next_cursor'])

    async def test_the_key_travels_in_a_header(self):
        self.serve_page()

        await self.call()

        self.assertEqual(
            self.requests[-1].headers['authorization'],
            f'Bearer {self.API_KEY}',
        )
        self.assertNotIn(self.API_KEY, str(self.requests[-1].url))


class ToolDescriptionTests(MockCrmTestCase):
    """The docstring is what the model reads to choose this tool."""

    async def test_the_tool_describes_itself_and_its_filters(self):
        async with Client(mcp) as client:
            listed = await client.list_tools()

        tool = next(t for t in listed.tools if t.name == 'list_clients')
        description = tool.description or ''

        for word in ('uncontacted', 'source', 'owner_id', 'since', 'until', 'next_cursor'):
            with self.subTest(word=word):
                self.assertIn(word, description)

    async def test_every_filter_is_optional(self):
        async with Client(mcp) as client:
            listed = await client.list_tools()

        tool = next(t for t in listed.tools if t.name == 'list_clients')

        self.assertEqual(tool.input_schema.get('required', []), [])
