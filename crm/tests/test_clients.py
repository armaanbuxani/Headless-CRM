"""owner_name on a client: who holds this lead, without a second request."""

from django.db import connection
from django.test.utils import CaptureQueriesContext

from crm.tests.base import ApiTestCase


class OwnerNameTests(ApiTestCase):
    """The denormalised name. `owner` still means the id, everywhere."""

    def setUp(self):
        self.agent = self.make_agent('agent0001', 'Priya', 'Nair')
        self.as_write()

    def test_the_owner_s_name_appears_in_the_list(self):
        self.make_crm_client('Held lead', owner=self.agent)

        row = self.client.get(self.CLIENTS_URL).json()['results'][0]

        self.assertEqual(row['owner'], self.agent.pk)
        self.assertEqual(row['owner_name'], 'Priya Nair')

    def test_the_owner_s_name_appears_on_the_detail_view(self):
        crm_client = self.make_crm_client('Held lead', owner=self.agent)

        body = self.client.get(f'{self.CLIENTS_URL}/{crm_client.id}').json()

        self.assertEqual(body['owner_name'], 'Priya Nair')

    def test_an_unassigned_client_reports_a_null_name(self):
        self.make_crm_client('Nobody holds this')

        row = self.client.get(self.CLIENTS_URL).json()['results'][0]

        self.assertIn('owner_name', row)
        self.assertIsNone(row['owner_name'])

    def test_creating_a_client_with_an_owner_returns_the_name(self):
        response = self.client.post(
            self.CLIENTS_URL,
            {'name': 'Fresh lead', 'owner': self.agent.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['owner_name'], 'Priya Nair')

    def test_owner_name_cannot_be_written(self):
        """It is derived. A caller sending one is ignored, not obeyed."""
        other = self.make_agent('agent0002', 'Omar', 'Haddad')
        crm_client = self.make_crm_client('Held lead', owner=self.agent)

        response = self.client.patch(
            f'{self.CLIENTS_URL}/{crm_client.id}',
            {'owner_name': 'Somebody Else'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['owner_name'], 'Priya Nair')

        crm_client.refresh_from_db()
        self.assertEqual(crm_client.owner_id, self.agent.pk)
        self.assertNotEqual(crm_client.owner_id, other.pk)

    def test_filtering_by_owner_id_still_works(self):
        other = self.make_agent('agent0002', 'Omar', 'Haddad')
        self.make_crm_client('Priya lead', owner=self.agent)
        self.make_crm_client('Omar lead', owner=other)

        results = self.client.get(f'{self.CLIENTS_URL}?owner={self.agent.pk}').json()['results']

        self.assertEqual([row['name'] for row in results], ['Priya lead'])
        self.assertEqual(results[0]['owner_name'], 'Priya Nair')


class OwnerNameCostTests(ApiTestCase):
    """The join, not a query per row.

    Asserting that the count does not grow with the page, rather than pinning
    an absolute number — an absolute one breaks the first time anything
    unrelated adds a query, for a reason that has nothing to do with this.
    """

    def setUp(self):
        for number in range(1, 21):
            agent = self.make_agent(f'agent{number:04d}', f'First{number}', f'Last{number}')
            self.make_crm_client(f'Lead {number}', owner=agent)
        self.as_read()

    def queries_for(self, limit):
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(f'{self.CLIENTS_URL}?limit={limit}')
            self.assertEqual(len(response.json()['results']), limit)
        return len(captured)

    def test_the_query_count_does_not_grow_with_the_page(self):
        self.assertEqual(self.queries_for(20), self.queries_for(1))
