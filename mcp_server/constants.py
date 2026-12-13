"""Fixed values for the MCP server.

Its own rather than imported from crm: this package has no Django on its path
and reaches the CRM over HTTP like any other client.
"""

SERVER_NAME = 'headless-crm'
SERVER_VERSION = '0.1.0'

# Where the CRM is, and the key that opens it. Both supplied by the
# environment — docker compose maps them in from .env, so the key is never
# written anywhere new.
API_URL_VAR = 'CRM_API_URL'
API_KEY_VAR = 'CRM_API_KEY'
