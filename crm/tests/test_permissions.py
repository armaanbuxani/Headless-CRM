from django.contrib.auth.models import User
from django.utils import timezone

from crm.constants import ApiKeyScope
from crm.models import ApiKey, SourceAdapter
from crm.tests.base import ApiTestCase


class ReadScopeTests(ApiTestCase):
    """A READ key may look at everything and change nothing."""

    def test_safe_methods_are_allowed(self):
        crm_client = self.make_crm_client()
        self.as_read()

        attempts = (
            ('get', self.CLIENTS_URL),
            ('get', f'{self.CLIENTS_URL}/{crm_client.id}'),
            ('options', self.CLIENTS_URL),
        )
        for method, url in attempts:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url)
                self.assertEqual(response.status_code, 200)

    def test_writes_are_refused(self):
        crm_client = self.make_crm_client()
        detail_url = f'{self.CLIENTS_URL}/{crm_client.id}'
        self.as_read()

        attempts = (
            ('post', self.CLIENTS_URL),
            ('put', detail_url),
            ('patch', detail_url),
            ('delete', detail_url),
        )
        for method, url in attempts:
            with self.subTest(method=method):
                response = getattr(self.client, method)(
                    url,
                    {'name': 'Should not be written'},
                    format='json',
                )
                self.assertEqual(response.status_code, 403)
                self.assertEqual(
                    response.json()['detail'],
                    'This API key is read-only.',
                )

        crm_client.refresh_from_db()
        self.assertEqual(crm_client.name, 'Test Person')


class WriteScopeTests(ApiTestCase):
    """A WRITE key may do everything a READ key can, and change things."""

    def test_write_key_may_create_update_and_delete(self):
        self.as_write()

        created = self.client.post(
            self.CLIENTS_URL,
            {'name': 'Written'},
            format='json',
        )
        self.assertEqual(created.status_code, 201)

        detail_url = f"{self.CLIENTS_URL}/{created.json()['id']}"

        patched = self.client.patch(
            detail_url,
            {'name': 'Renamed'},
            format='json',
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()['name'], 'Renamed')

        deleted = self.client.delete(detail_url)
        self.assertEqual(deleted.status_code, 204)


class NoCredentialsTests(ApiTestCase):
    def test_a_logged_in_django_user_without_a_key_is_still_refused(self):
        """Nothing human authenticates against this API. An admin session is
        not an API credential, so it buys no access at all."""
        user = User.objects.create_superuser(
            username='admin',
            email='admin@example.com',
            password='not-a-real-password',
        )
        self.client.force_login(user)
        self.as_anon()

        response = self.client.get(self.CLIENTS_URL)
        self.assertEqual(response.status_code, 401)


class ScopeMatrixTests(ApiTestCase):
    """Three scopes against two doors.

    Written as a matrix because the hole this closes was exactly the cell
    nobody had written a test for: an INGEST key reading every client.
    """

    def setUp(self):
        self.adapter = SourceAdapter.objects.create(slug='bayut', name='Bayut')

    def read(self, scope):
        getattr(self, f'as_{scope}')()
        return self.client.get(self.CLIENTS_URL).status_code

    def deliver(self, scope):
        getattr(self, f'as_{scope}')()
        return self.client.post(
            f'{self.INGEST_URL}/bayut',
            {'name': 'Fatima Al-Rashid'},
            format='json',
        ).status_code

    def test_read_key_reads_but_cannot_deliver(self):
        self.assertEqual(self.read('read'), 200)
        self.assertEqual(self.deliver('read'), 403)

    def test_ingest_key_delivers_but_cannot_read(self):
        self.assertEqual(self.deliver('ingest'), 202)
        self.assertEqual(self.read('ingest'), 403)

    def test_write_key_does_both(self):
        self.assertEqual(self.read('write'), 200)
        self.assertIn(self.deliver('write'), (201, 202))

    def test_an_ingest_key_cannot_create_a_client_by_the_front_door(self):
        """Otherwise the restriction is decoration — the source just uses
        /v1/clients instead."""
        self.as_ingest()
        response = self.client.post(
            self.CLIENTS_URL,
            {'name': 'Straight in'},
            format='json',
        )
        self.assertEqual(response.status_code, 403)

    def test_an_ingest_key_cannot_touch_adapters(self):
        """The endpoint where a source could rewrite its own mapping."""
        self.as_ingest()

        self.assertEqual(self.client.get(self.ADAPTERS_URL).status_code, 403)
        self.assertEqual(
            self.client.patch(
                f'{self.ADAPTERS_URL}/bayut',
                {'mapping': {'name': 'anything'}},
                format='json',
            ).status_code,
            403,
        )

    def test_no_key_is_401_and_wrong_scope_is_403(self):
        """Different answers to different questions. Collapsing them is the
        usual bug."""
        self.as_anon()
        self.assertEqual(
            self.client.post(f'{self.INGEST_URL}/bayut', {}, format='json').status_code,
            401,
        )

        self.as_read()
        self.assertEqual(
            self.client.post(f'{self.INGEST_URL}/bayut', {}, format='json').status_code,
            403,
        )

    def test_a_revoked_ingest_key_is_401(self):
        api_key, raw_key = ApiKey.issue(name='Revoked', scope=ApiKeyScope.INGEST)
        api_key.revoked_at = timezone.now()
        api_key.save()

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {raw_key}')
        response = self.client.post(
            f'{self.INGEST_URL}/bayut',
            {'name': 'Fatima'},
            format='json',
        )

        self.assertEqual(response.status_code, 401)


class AgentsAndStatsScopeTests(ApiTestCase):
    """The two endpoints added in 5.2 inherit the scope rules unchanged.

    No new permission class: `HasRequiredScope` is method-based and applied
    globally, so a READ key reads both and an INGEST key reads neither. Worth
    a test precisely because nothing was written to make it so.
    """

    def setUp(self):
        self.make_agent('agent0001', 'Priya', 'Nair')
        self.urls = (self.AGENTS_URL, self.STATS_URL)

    def test_no_key_is_refused_on_both(self):
        self.as_anon()

        for url in self.urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 401)

    def test_a_read_key_may_read_both(self):
        self.as_read()

        for url in self.urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_a_write_key_may_read_both(self):
        self.as_write()

        for url in self.urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_an_ingest_key_may_read_neither(self):
        """The narrow key lives in a third party's system. It delivers leads
        and learns nothing about the agency."""
        self.as_ingest()

        for url in self.urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(
                    response.json()['detail'],
                    'This API key cannot read.',
                )

    def test_a_revoked_key_is_refused_on_both(self):
        api_key, raw_key = ApiKey.issue(name='Revoked', scope=ApiKeyScope.READ)
        api_key.revoked_at = timezone.now()
        api_key.save()
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {raw_key}')

        for url in self.urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 401)

    def test_stats_takes_nothing_but_a_get(self):
        self.as_write()

        for method in ('post', 'put', 'patch', 'delete'):
            with self.subTest(method=method):
                response = getattr(self.client, method)(self.STATS_URL, {}, format='json')
                self.assertEqual(response.status_code, 405)
