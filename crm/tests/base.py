from django.contrib.auth.models import Group, User
from rest_framework.test import APITestCase

from crm.constants import AGENTS_GROUP_NAME, ApiKeyScope
from crm.models import ApiKey, Client


class ApiTestCase(APITestCase):
    """Base for every API test: one read key, one write key, issued once.

    setUpTestData runs per class rather than per test, so the keys are created
    once and rolled back with the class. Nothing here mutates them — a test
    that needs a revoked or otherwise altered key issues its own.
    """

    CLIENTS_URL = '/v1/clients'
    ACTIVITIES_URL = '/v1/activities'
    ADAPTERS_URL = '/v1/adapters'
    INGEST_URL = '/v1/ingest'
    LEAD_EVENTS_URL = '/v1/lead-events'
    SUGGEST_URL = '/v1/adapters/suggest'
    AGENTS_URL = '/v1/agents'
    STATS_URL = '/v1/stats'

    @classmethod
    def setUpTestData(cls):
        _, cls.read_key = ApiKey.issue(
            name='Test — read only',
            scope=ApiKeyScope.READ,
        )
        _, cls.write_key = ApiKey.issue(
            name='Test — read and write',
            scope=ApiKeyScope.WRITE,
        )
        _, cls.ingest_key = ApiKey.issue(
            name='Test — deliver leads only',
            scope=ApiKeyScope.INGEST,
        )

    def as_read(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.read_key}')

    def as_write(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.write_key}')

    def as_ingest(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.ingest_key}')

    def as_anon(self):
        self.client.credentials()

    def make_crm_client(self, name='Test Person', **kwargs):
        """A crm.models.Client row — named to stay distinct from self.client,
        which is the HTTP test client."""
        return Client.objects.create(name=name, **kwargs)

    def make_agent(self, username, first_name='', last_name='', in_group=True):
        """A user who can own clients.

        In the Agents group unless a test is specifically about somebody who
        is not — which is the case the stats breakdown has to account for.
        """
        user = User.objects.create(
            username=username,
            first_name=first_name,
            last_name=last_name,
            email=f'{username}@example.com',
        )
        if in_group:
            group, _ = Group.objects.get_or_create(name=AGENTS_GROUP_NAME)
            group.user_set.add(user)
        return user
