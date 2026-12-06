from rest_framework.test import APITestCase

from crm.constants import ApiKeyScope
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
