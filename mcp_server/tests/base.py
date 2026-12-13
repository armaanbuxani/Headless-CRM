"""Shared scaffolding: a CRM that answers whatever a test says it answers.

No CRM runs during these tests and no container needs to be up. What is worth
testing here is what a tool returns and what a failure reads like — httpx is
somebody else's test suite.
"""

import os
import unittest

import httpx2

from mcp_server import api
from mcp_server.constants import API_KEY_VAR, API_URL_VAR

BASE_URL = 'http://crm.test/v1'
A_CLIENT = {
    'id': '504738d8-f36c-4fd8-9add-2797fd16d0cb',
    'name': 'Laura Volkov',
    'email': 'laura.volkov780793@example.com',
    'phone': '+971564461617',
    'source': 'whatsapp',
    'notes': '',
    'uncontacted': True,
    'follow_up_at': None,
    'last_activity_at': '2026-12-07T00:00:00Z',
    'owner': 57,
    'owner_name': 'Charlotte Sokolova',
    'created_at': '2026-12-06T23:59:45Z',
    'updated_at': '2026-12-06T23:59:45Z',
}


AN_ACTIVITY = {
    'id': 'a1111111-1111-4111-8111-111111111111',
    'client': A_CLIENT['id'],
    'type': 'PHONE_CALL',
    'title': 'Call about availability',
    'body': '',
    'occurred_at': '2026-12-06T18:00:00Z',
    'performed_by': 57,
    'editable': True,
    'created_at': '2026-12-06T18:00:00Z',
    'updated_at': '2026-12-06T18:00:00Z',
}

# What the CRM returns for one client: the record, a bounded slice of the
# timeline, and the real number of entries behind that slice.
A_DETAIL = {**A_CLIENT, 'activities': [AN_ACTIVITY], 'activity_count': 4992}

THE_PRIYAS = [
    {'id': 55, 'name': 'Priya Nair'},
    {'id': 128, 'name': 'Priya Whitfield'},
    {'id': 173, 'name': 'Priya Qureshi'},
    {'id': 200, 'name': 'Priya Siddiqui'},
]


class MockCrmTestCase(unittest.IsolatedAsyncioTestCase):
    """Installs a stand-in CRM and records every request made to it."""

    API_KEY = 'secret-key-that-must-never-be-echoed'

    def setUp(self):
        os.environ[API_URL_VAR] = BASE_URL
        os.environ[API_KEY_VAR] = self.API_KEY
        self.requests = []
        api._client = None

    def tearDown(self):
        api._client = None

    def serve(self, handler):
        """Point the API module at a CRM that responds however `handler` says."""

        def record(request):
            self.requests.append(request)
            return handler(request)

        api._client = httpx2.AsyncClient(
            base_url=BASE_URL,
            transport=httpx2.MockTransport(record),
            headers={'Authorization': f'Bearer {self.API_KEY}'},
        )

    def serve_page(self, results=None, next_url=None):
        """A CRM holding one page of clients."""
        body = {
            'next': next_url,
            'previous': None,
            'results': [A_CLIENT] if results is None else results,
        }
        self.serve(lambda request: httpx2.Response(200, json=body))

    def serve_routes(self, routes, fallback=None):
        """A CRM that answers differently depending on what is asked of it.

        Needed from the moment a tool makes more than one call: logging an
        activity posts it and then reads the client back, and a stub that
        answers both the same way cannot tell those apart.

        `routes` maps (method, path-fragment) to a Response or a callable.
        """

        def route(request):
            for (method, fragment), response in routes.items():
                if request.method == method and fragment in str(request.url):
                    return response(request) if callable(response) else response
            if fallback is not None:
                return fallback
            raise AssertionError(f'no route for {request.method} {request.url}')

        self.serve(route)

    def serve_json(self, body, status=200):
        """A CRM returning one record rather than a page."""
        self.serve(lambda request: httpx2.Response(status, json=body))

    def serve_status(self, status, json=None, text=None):
        """A CRM that refuses."""
        if text is not None:
            self.serve(lambda request: httpx2.Response(status, text=text))
        else:
            self.serve(lambda request: httpx2.Response(status, json=json or {}))

    @property
    def last_query(self):
        return dict(self.requests[-1].url.params)
