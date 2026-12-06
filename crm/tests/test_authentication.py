import hashlib

from django.utils import timezone

from crm.constants import ApiKeyScope
from crm.models import ApiKey
from crm.tests.base import ApiTestCase


class AuthenticationTests(ApiTestCase):
    """What ApiKeyAuthentication accepts, and what it refuses."""

    def test_no_header_is_rejected(self):
        self.as_anon()
        response = self.client.get(self.CLIENTS_URL)
        self.assertEqual(response.status_code, 401)

    def test_non_bearer_scheme_is_rejected(self):
        # The class returns None rather than raising, leaving the refusal to
        # the permission layer. The result must still be a 401.
        self.client.credentials(HTTP_AUTHORIZATION='Basic abc123')
        response = self.client.get(self.CLIENTS_URL)
        self.assertEqual(response.status_code, 401)

    def test_bearer_without_a_token_explains_the_format(self):
        self.client.credentials(HTTP_AUTHORIZATION='Bearer')
        response = self.client.get(self.CLIENTS_URL)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json()['detail'],
            'Authorization header must be: Bearer <key>',
        )

    def test_bearer_with_extra_segments_is_rejected(self):
        self.client.credentials(HTTP_AUTHORIZATION='Bearer one two')
        response = self.client.get(self.CLIENTS_URL)
        self.assertEqual(response.status_code, 401)

    def test_valid_key_is_accepted(self):
        self.as_read()
        response = self.client.get(self.CLIENTS_URL)
        self.assertEqual(response.status_code, 200)

    def test_unknown_key_is_rejected(self):
        self.client.credentials(HTTP_AUTHORIZATION='Bearer never-issued')
        response = self.client.get(self.CLIENTS_URL)
        self.assertEqual(response.status_code, 401)

    def test_revoked_key_is_indistinguishable_from_an_unknown_one(self):
        """Same status and same body, so a caller holding a dead key learns
        nothing about whether it was ever real."""
        api_key, raw_key = ApiKey.issue(
            name='Test — to revoke',
            scope=ApiKeyScope.READ,
        )
        api_key.revoked_at = timezone.now()
        api_key.save()

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {raw_key}')
        revoked = self.client.get(self.CLIENTS_URL)

        self.client.credentials(HTTP_AUTHORIZATION='Bearer never-issued')
        unknown = self.client.get(self.CLIENTS_URL)

        self.assertEqual(revoked.status_code, 401)
        self.assertEqual(revoked.status_code, unknown.status_code)
        self.assertEqual(revoked.json(), unknown.json())

    def test_plaintext_key_is_never_stored(self):
        api_key, raw_key = ApiKey.issue(
            name='Test — storage',
            scope=ApiKeyScope.READ,
        )
        api_key.refresh_from_db()

        self.assertEqual(
            api_key.key_hash,
            hashlib.sha256(raw_key.encode()).hexdigest(),
        )
        # key_prefix is a deliberate 8-character fingerprint for identifying a
        # key in a list. It has to stay a fragment, never the whole thing.
        self.assertEqual(len(api_key.key_prefix), 8)
        self.assertTrue(raw_key.startswith(api_key.key_prefix))
        self.assertNotIn(
            raw_key,
            (api_key.name, api_key.key_hash, api_key.key_prefix),
        )

    def test_anonymous_response_challenges_with_bearer(self):
        """401 rather than 403 depends on authenticate_header existing.

        DRF downgrades an unauthenticated refusal to 403 when the
        authentication class offers no challenge, so removing that method
        would silently change the shape of every anonymous response.
        """
        self.as_anon()
        response = self.client.get(self.CLIENTS_URL)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response['WWW-Authenticate'], 'Bearer')
