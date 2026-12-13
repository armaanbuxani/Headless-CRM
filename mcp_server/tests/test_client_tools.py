"""get_client, search_clients and list_agents — the rest of the read tools."""

from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError

from mcp_server import api
from mcp_server.constants import DEFAULT_TIMELINE_LENGTH
from mcp_server.tests.base import A_CLIENT, A_DETAIL, THE_PRIYAS, MockCrmTestCase


class ToolCallMixin:
    async def call(self, tool, **arguments):
        async with Client(mcp_server()) as client:
            result = await client.call_tool(tool, arguments)
        self.assertFalse(result.is_error, getattr(result.content[0], 'text', ''))
        return result.structured_content


def mcp_server():
    from mcp_server.server import mcp

    return mcp


class GetClientTests(ToolCallMixin, MockCrmTestCase):
    """One person, with as much history as was asked for."""

    async def test_the_record_comes_back_whole(self):
        self.serve_json(A_DETAIL)

        body = await self.call('get_client', client_id=A_CLIENT['id'])

        self.assertEqual(body, A_DETAIL)

    async def test_the_id_is_part_of_the_address(self):
        self.serve_json(A_DETAIL)

        await self.call('get_client', client_id=A_CLIENT['id'])

        self.assertIn(A_CLIENT['id'], str(self.requests[-1].url))

    async def test_the_default_timeline_length_is_asked_for(self):
        self.serve_json(A_DETAIL)

        await self.call('get_client', client_id=A_CLIENT['id'])

        self.assertEqual(
            self.last_query['activities'], str(DEFAULT_TIMELINE_LENGTH)
        )

    async def test_a_caller_may_ask_for_a_longer_timeline(self):
        self.serve_json(A_DETAIL)

        await self.call('get_client', client_id=A_CLIENT['id'], timeline_limit=75)

        self.assertEqual(self.last_query['activities'], '75')

    async def test_a_caller_may_ask_for_no_timeline(self):
        self.serve_json({**A_CLIENT, 'activities': [], 'activity_count': 4992})

        body = await self.call(
            'get_client', client_id=A_CLIENT['id'], timeline_limit=0
        )

        self.assertEqual(self.last_query['activities'], '0')
        self.assertEqual(body['activities'], [])

    async def test_a_negative_timeline_is_treated_as_none(self):
        self.serve_json(A_DETAIL)

        await self.call('get_client', client_id=A_CLIENT['id'], timeline_limit=-5)

        self.assertEqual(self.last_query['activities'], '0')

    async def test_the_true_total_survives_the_journey(self):
        """The model has to be able to tell a short timeline from a truncated
        one, and `activity_count` is the only thing that says which."""
        self.serve_json(A_DETAIL)

        body = await self.call('get_client', client_id=A_CLIENT['id'])

        self.assertEqual(body['activity_count'], 4992)
        self.assertEqual(len(body['activities']), 1)

    async def test_an_unknown_client_says_so_rather_than_returning_nothing(self):
        self.serve_status(404, {'detail': 'No Client matches the given query.'})

        with self.assertRaises(ToolError) as raised:
            await api.get('/clients/does-not-exist')

        self.assertIn('no record', str(raised.exception))


class SearchClientsTests(ToolCallMixin, MockCrmTestCase):
    """Finding somebody by name — and only by name."""

    async def test_the_query_goes_to_the_search_box_not_the_name_filter(self):
        """`name` is the precise filter and still exists. `q` is the box that
        also reads phone numbers and email addresses, which is the only way a
        collided name is recoverable."""
        self.serve_page()

        await self.call('search_clients', query='nair')

        self.assertEqual(self.last_query['q'], 'nair')
        self.assertNotIn('name', self.last_query)

    async def test_a_phone_number_is_passed_through_untouched(self):
        """Normalising is the CRM's job — it knows what it stored."""
        self.serve_page()

        await self.call('search_clients', query='+971 56 446 1617')

        self.assertEqual(self.last_query['q'], '+971 56 446 1617')

    async def test_results_have_the_same_shape_as_the_list_tool(self):
        self.serve_page(next_url='http://web:8000/v1/clients?cursor=cD0yMDI2')

        body = await self.call('search_clients', query='nair')

        self.assertEqual(body['clients'], [A_CLIENT])
        self.assertEqual(body['next_cursor'], 'cD0yMDI2')

    async def test_nobody_of_that_name_is_an_empty_list(self):
        self.serve_page(results=[])

        body = await self.call('search_clients', query='zzzz')

        self.assertEqual(body['clients'], [])
        self.assertIsNone(body['next_cursor'])

    async def test_a_cursor_continues_the_same_search(self):
        self.serve_page()

        await self.call('search_clients', query='nair', cursor='cD0yMDI2')

        self.assertEqual(self.last_query['q'], 'nair')
        self.assertEqual(self.last_query['cursor'], 'cD0yMDI2')

    async def test_the_description_says_what_it_searches(self):
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()

        tool = next(t for t in listed.tools if t.name == 'search_clients')

        for word in ('phone', 'email'):
            with self.subTest(word=word):
                self.assertIn(word, (tool.description or '').lower())

    async def test_the_description_warns_that_names_are_not_identifiers(self):
        """Hundreds of clients share a full name. A model that treats the
        first row as the answer will confidently describe a stranger."""
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()

        description = next(
            t.description or '' for t in listed.tools if t.name == 'search_clients'
        ).lower()

        self.assertIn('not identifiers', description)
        self.assertIn('ask', description)

    async def test_the_description_separates_clients_from_staff(self):
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()

        descriptions = {t.name: (t.description or '').lower() for t in listed.tools}

        self.assertIn('list_agents', descriptions['search_clients'])
        self.assertIn('staff', descriptions['search_clients'])
        self.assertIn('staff', descriptions['list_agents'])


class ListAgentsTests(ToolCallMixin, MockCrmTestCase):
    """Where an owner_id comes from."""

    async def test_the_whole_directory_needs_no_name(self):
        self.serve_page(results=THE_PRIYAS)

        body = await self.call('list_agents')

        self.assertNotIn('name', self.last_query)
        self.assertEqual(body['agents'], THE_PRIYAS)

    async def test_a_name_is_sent_as_a_filter(self):
        self.serve_page(results=THE_PRIYAS)

        await self.call('list_agents', name='Priya')

        self.assertEqual(self.last_query['name'], 'Priya')

    async def test_every_match_comes_back_rather_than_one(self):
        """Eight agents in the seeded database are called Priya. Returning one
        of them would answer a different question than the one asked."""
        self.serve_page(results=THE_PRIYAS)

        body = await self.call('list_agents', name='Priya')

        self.assertEqual(len(body['agents']), 4)
        self.assertEqual(
            [agent['id'] for agent in body['agents']],
            [55, 128, 173, 200],
        )

    async def test_no_such_agent_is_an_answer_not_an_error(self):
        self.serve_page(results=[])

        body = await self.call('list_agents', name='Nobody')

        self.assertEqual(body['agents'], [])
        self.assertIsNone(body['next_cursor'])

    async def test_agents_carry_no_contact_details(self):
        self.serve_page(results=THE_PRIYAS)

        body = await self.call('list_agents')

        self.assertEqual(set(body['agents'][0]), {'id', 'name'})

    async def test_the_description_tells_a_model_to_ask_when_unsure(self):
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()

        tool = next(t for t in listed.tools if t.name == 'list_agents')
        description = (tool.description or '').lower()

        self.assertIn('owner_id', description)
        self.assertIn('ask', description)


class ToolSurfaceTests(MockCrmTestCase):
    """What a host sees when it asks what this server can do."""

    async def test_every_tool_is_listed(self):
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()

        self.assertEqual(
            sorted(tool.name for tool in listed.tools),
            ['get_client', 'get_stats', 'list_agents', 'list_clients',
             'log_activity', 'ping', 'search_clients'],
        )

    async def test_only_the_genuinely_required_arguments_are_required(self):
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()

        required = {
            tool.name: tool.input_schema.get('required', [])
            for tool in listed.tools
        }

        self.assertEqual(required['get_client'], ['client_id'])
        self.assertEqual(required['search_clients'], ['query'])
        self.assertEqual(required['list_agents'], [])
        self.assertEqual(required['list_clients'], [])
