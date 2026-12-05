from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from crm.models import ApiKey


class ApiKeyAuthentication(BaseAuthentication):
    """Authenticate by bearer token, matched against a stored hash.

    The plaintext key is never stored, so the incoming key is hashed and
    looked up. A match proves the caller holds a real key without the
    database ever containing one.
    """

    keyword = 'Bearer'

    def authenticate(self, request):
        header = get_authorization_header(request).split()

        if not header:
            # No opinion — let the permission layer refuse it.
            return None

        if header[0].decode().lower() != self.keyword.lower():
            return None

        if len(header) != 2:
            raise AuthenticationFailed(
                'Authorization header must be: Bearer <key>'
            )

        raw_key = header[1].decode()
        api_key = ApiKey.objects.filter(
            key_hash=ApiKey.hash_key(raw_key),
            revoked_at__isnull=True,
        ).first()

        if api_key is None:
            # Unknown and revoked are the same answer: the caller learns
            # nothing about whether the key ever existed.
            raise AuthenticationFailed('Invalid or revoked API key.')

        # No user — nothing human authenticates against this API.
        return (None, api_key)

    def authenticate_header(self, request):
        return self.keyword


class ApiKeyAuthenticationScheme(OpenApiAuthenticationExtension):
    """Describes the scheme to drf-spectacular so /v1/docs offers an
    Authorize button. Documentation only — no runtime behaviour."""

    target_class = 'crm.authentication.ApiKeyAuthentication'
    name = 'ApiKeyAuth'

    def get_security_definition(self, auto_schema):
        return {
            'type': 'http',
            'scheme': 'bearer',
            'description': 'Issue a key with: manage.py create_api_key',
        }
