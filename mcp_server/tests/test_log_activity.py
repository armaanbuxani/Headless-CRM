"""log_activity — the only tool that changes anything."""

import json

import httpx2
from mcp import Client

from mcp_server.tests.base import A_CLIENT, AN_ACTIVITY, MockCrmTestCase


def mcp_server():
    from mcp_server.server import mcp

    return mcp


RETIRED = {**A_CLIENT, 'uncontacted': False, 'last_activity_at': '2026-12-13T12:00:00Z'}


class LogActivityTests(MockCrmTestCase):
    """Writes the entry, then says what the write did to the client."""

    def serve_write(self, client=None, activity=None):
        self.serve_routes({
            ('POST', '/activities'): httpx2.Response(201, json=activity or AN_ACTIVITY),
            ('GET', '/clients/'): httpx2.Response(200, json=client or RETIRED),
        })

    async def call(self, **arguments):
        async with Client(mcp_server()) as client:
            result = await client.call_tool('log_activity', arguments)
        self.assertFalse(result.is_error, getattr(result.content[0], 'text', ''))
        return result.structured_content

    @property
    def posted(self):
        """The most recent write, not the first.

        `self.requests` accumulates across subTests, so taking the first POST
        asserted against the first iteration forever and the rest passed or
        failed by accident.
        """
        writes = [r for r in self.requests if r.method == 'POST']
        return json.loads(writes[-1].content)

    async def test_the_entry_reaches_the_crm(self):
        self.serve_write()

        await self.call(client_id=A_CLIENT['id'], type='PHONE_CALL')

        self.assertEqual(self.posted['client'], A_CLIENT['id'])
        self.assertEqual(self.posted['type'], 'PHONE_CALL')

    async def test_every_offered_type_is_accepted(self):
        for kind in ('PHONE_CALL', 'MESSAGE', 'MEETING', 'NOTE'):
            with self.subTest(type=kind):
                self.serve_write()
                await self.call(client_id=A_CLIENT['id'], type=kind)
                self.assertEqual(self.posted['type'], kind)

    async def test_a_system_type_never_reaches_the_crm(self):
        """Refused by the schema before the tool runs, so the request that
        would forge an assignment is never made at all."""
        self.serve_write()

        async with Client(mcp_server()) as client:
            result = await client.call_tool(
                'log_activity', {'client_id': A_CLIENT['id'], 'type': 'ASSIGNMENT'}
            )

        self.assertTrue(result.is_error)
        self.assertEqual(self.requests, [])

    async def test_the_refusal_names_what_is_allowed(self):
        self.serve_write()

        async with Client(mcp_server()) as client:
            result = await client.call_tool(
                'log_activity', {'client_id': A_CLIENT['id'], 'type': 'ASSIGNMENT'}
            )

        message = result.content[0].text
        for kind in ('PHONE_CALL', 'MESSAGE', 'MEETING', 'NOTE'):
            with self.subTest(type=kind):
                self.assertIn(kind, message)

    async def test_the_time_defaults_to_now(self):
        self.serve_write()

        await self.call(client_id=A_CLIENT['id'], type='NOTE')

        self.assertTrue(self.posted['occurred_at'])

    async def test_a_given_time_is_sent_as_given(self):
        self.serve_write()

        await self.call(
            client_id=A_CLIENT['id'], type='MEETING',
            occurred_at='2026-12-20T10:00:00Z',
        )

        self.assertEqual(self.posted['occurred_at'], '2026-12-20T10:00:00Z')

    async def test_an_unnamed_agent_stays_unnamed(self):
        """This field records who made the call. A guess in it is worse than
        a blank, so the tool sends nothing rather than inventing somebody."""
        self.serve_write()

        await self.call(client_id=A_CLIENT['id'], type='PHONE_CALL')

        self.assertIsNone(self.posted['performed_by'])

    async def test_a_named_agent_is_passed_through(self):
        self.serve_write()

        await self.call(client_id=A_CLIENT['id'], type='PHONE_CALL', performed_by=57)

        self.assertEqual(self.posted['performed_by'], 57)

    async def test_the_client_comes_back_as_they_now_stand(self):
        """A tool that hides its own side effects is the same problem as a
        flag flipping with nothing on the timeline to explain it."""
        self.serve_write()

        body = await self.call(client_id=A_CLIENT['id'], type='PHONE_CALL')

        self.assertEqual(body['client']['uncontacted'], False)
        self.assertEqual(body['client']['last_activity_at'], '2026-12-13T12:00:00Z')
        self.assertEqual(body['client']['name'], A_CLIENT['name'])

    async def test_the_written_entry_comes_back_too(self):
        self.serve_write()

        body = await self.call(client_id=A_CLIENT['id'], type='PHONE_CALL')

        self.assertEqual(body['activity'], AN_ACTIVITY)

    async def test_the_client_is_read_after_the_write_not_before(self):
        self.serve_write()

        await self.call(client_id=A_CLIENT['id'], type='PHONE_CALL')

        self.assertEqual([r.method for r in self.requests], ['POST', 'GET'])


class WriteFailureTests(MockCrmTestCase):
    """Two calls means two ways to fail, and they are not the same thing."""

    async def attempt(self, **arguments):
        async with Client(mcp_server()) as client:
            return await client.call_tool('log_activity', arguments)

    async def test_a_refused_write_is_an_error(self):
        self.serve_routes({
            ('POST', '/activities'): httpx2.Response(
                403, json={'detail': 'This API key is read-only.'}
            ),
        })

        result = await self.attempt(client_id=A_CLIENT['id'], type='PHONE_CALL')

        self.assertTrue(result.is_error)
        self.assertIn('read-only', result.content[0].text)

    async def test_a_rejected_write_reads_as_a_sentence(self):
        """DRF answers a bad write keyed by field. A model acts on prose."""
        self.serve_routes({
            ('POST', '/activities'): httpx2.Response(
                400, json={'client': ['Invalid pk "x" - object does not exist.']}
            ),
        })

        result = await self.attempt(client_id='x', type='NOTE')

        message = result.content[0].text
        self.assertIn('client: Invalid pk', message)
        self.assertNotIn('{', message)

    async def test_a_failed_read_back_does_not_report_failure(self):
        """The entry exists. Calling this an error invites the model to try
        again and log the same call twice — the one mistake this tool cannot
        take back."""
        self.serve_routes({
            ('POST', '/activities'): httpx2.Response(201, json=AN_ACTIVITY),
            ('GET', '/clients/'): httpx2.Response(500, json={}),
        })

        result = await self.attempt(client_id=A_CLIENT['id'], type='PHONE_CALL')

        self.assertFalse(result.is_error)
        body = result.structured_content
        self.assertEqual(body['activity'], AN_ACTIVITY)
        self.assertIsNone(body['client'])
        self.assertIn('was written', body['note'])

    async def test_nothing_is_written_twice_on_a_read_failure(self):
        self.serve_routes({
            ('POST', '/activities'): httpx2.Response(201, json=AN_ACTIVITY),
            ('GET', '/clients/'): httpx2.Response(500, json={}),
        })

        await self.attempt(client_id=A_CLIENT['id'], type='PHONE_CALL')

        self.assertEqual(len([r for r in self.requests if r.method == 'POST']), 1)


class ToolDescriptionTests(MockCrmTestCase):
    """What the model is told before it decides to write anything."""

    async def description(self):
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()
        description = next(
            t.description or '' for t in listed.tools if t.name == 'log_activity'
        )
        # Docstrings wrap, so a phrase worth asserting on may carry a newline
        # in the middle of it.
        return ' '.join(description.split()).lower()

    async def test_it_warns_that_calling_twice_writes_twice(self):
        self.assertIn('twice', await self.description())

    async def test_it_says_a_note_does_not_retire_a_lead(self):
        description = await self.description()

        self.assertIn('note', description)
        self.assertIn('still waiting', description)

    async def test_it_says_contact_does_retire_a_lead(self):
        self.assertIn('drops out of the lead inbox', await self.description())

    async def test_it_tells_the_model_not_to_guess_an_agent(self):
        self.assertIn('rather than guessing', await self.description())

    async def test_the_offered_types_are_advertised_as_an_enum(self):
        """So the model reads the four values rather than discovering them by
        being refused."""
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()

        tool = next(t for t in listed.tools if t.name == 'log_activity')

        self.assertEqual(
            tool.input_schema['properties']['type']['enum'],
            ['PHONE_CALL', 'MESSAGE', 'MEETING', 'NOTE'],
        )

    async def test_only_the_unguessable_arguments_are_required(self):
        async with Client(mcp_server()) as client:
            listed = await client.list_tools()

        tool = next(t for t in listed.tools if t.name == 'log_activity')

        self.assertEqual(tool.input_schema['required'], ['client_id', 'type'])
