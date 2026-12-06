from django.contrib.auth.models import User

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
