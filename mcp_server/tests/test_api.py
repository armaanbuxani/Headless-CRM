"""What a failure reads like by the time it reaches the model."""

import os

import httpx2
from mcp.server.mcpserver.exceptions import ToolError

from mcp_server import api
from mcp_server.constants import API_URL_VAR
from mcp_server.tests.base import MockCrmTestCase


class FailureMessageTests(MockCrmTestCase):
    """Four different problems with four different fixes.

    Collapsing them into one message leaves the model to guess which, and
    then to act on the guess.
    """

    async def message_for(self, **kwargs):
        with self.assertRaises(ToolError) as raised:
            await api.get('/clients')
        return str(raised.exception)

    async def test_a_rejected_key_says_so(self):
        self.serve_status(401, {'detail': 'Invalid API key.'})

        message = await self.message_for()

        self.assertIn('rejected the API key', message)
        self.assertIn('CRM_API_KEY', message)

    async def test_a_rejected_key_never_echoes_the_key(self):
        self.serve_status(401, {'detail': f'Invalid key {self.API_KEY}'})

        message = await self.message_for()

        self.assertNotIn(self.API_KEY, message)

    async def test_a_narrow_scope_is_distinct_from_a_bad_key(self):
        self.serve_status(403, {'detail': 'This API key cannot read.'})

        message = await self.message_for()

        self.assertIn('not allowed', message)
        self.assertIn('This API key cannot read.', message)
        self.assertNotIn('rejected the API key', message)

    async def test_a_missing_record_says_so(self):
        self.serve_status(404, {'detail': 'Not found.'})

        self.assertIn('no record', await self.message_for())

    async def test_an_html_error_page_is_not_passed_through(self):
        """Django's debug page is three hundred characters that tell a model
        nothing and cost it plenty."""
        self.serve_status(400, text='<!DOCTYPE html><html><title>DisallowedHost</title>')

        message = await self.message_for()

        self.assertNotIn('DOCTYPE', message)
        self.assertNotIn('<html>', message)
        self.assertIn('no machine-readable detail', message)

    async def test_a_json_validation_detail_is_passed_through(self):
        self.serve_status(400, {'detail': 'Datetime has wrong format.'})

        self.assertIn('Datetime has wrong format.', await self.message_for())

    async def test_an_unreachable_crm_is_distinct_from_a_refusal(self):
        def refuse(request):
            raise httpx2.ConnectError('nope', request=request)

        self.serve(refuse)

        message = await self.message_for()

        self.assertIn('could not be reached', message)
        self.assertIn('not running', message)

    async def test_a_timeout_says_how_long_it_waited(self):
        def hang(request):
            raise httpx2.ReadTimeout('slow', request=request)

        self.serve(hang)

        message = await self.message_for()

        self.assertIn('did not answer within', message)

    async def test_a_server_fault_is_named_as_the_crm_s_fault(self):
        self.serve_status(503)

        message = await self.message_for()

        self.assertIn('503', message)
        self.assertIn('fault at the CRM', message)

    async def test_no_configured_address_is_caught_before_any_request(self):
        os.environ[API_URL_VAR] = ''
        self.serve_page()

        message = await self.message_for()

        self.assertIn('no CRM address configured', message)
        self.assertEqual(self.requests, [])


class CursorTests(MockCrmTestCase):
    """The API pages with a whole URL. A model has no use for one."""

    def test_the_token_is_taken_out_of_the_next_link(self):
        url = 'http://web:8000/v1/clients?cursor=cD0yMDI2&limit=2&uncontacted=true'

        self.assertEqual(api.cursor_from(url), 'cD0yMDI2')

    def test_an_internal_hostname_is_never_handed_back(self):
        url = 'http://web:8000/v1/clients?cursor=cD0yMDI2'

        self.assertNotIn('web:8000', api.cursor_from(url))

    def test_no_next_link_means_no_cursor(self):
        self.assertIsNone(api.cursor_from(None))
        self.assertIsNone(api.cursor_from(''))

    def test_a_link_without_a_cursor_yields_nothing(self):
        self.assertIsNone(api.cursor_from('http://web:8000/v1/clients?limit=2'))
