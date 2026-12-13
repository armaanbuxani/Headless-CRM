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

# How long to wait on the CRM before giving up. A model waiting on a hung
# request cannot tell slow from broken, and neither can the person who asked
# it the question — a timeout turns silence into a sentence it can report.
REQUEST_TIMEOUT_SECONDS = 10.0

# How many records a tool returns in one call, and the ceiling a caller may
# ask for. The API's own cap is 200; this is lower because every record goes
# into a context window rather than onto a screen.
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 50

# How much of a client's timeline get_client asks for. The CRM holds its own
# ceiling and reduces anything larger, so this is a default rather than a cap
# — that constant lives in the CRM, and this package cannot import it.
DEFAULT_TIMELINE_LENGTH = 20

# How many agents the statistics tool forwards by default. The CRM returns
# every one of them — 252 of them is 19 KB, roughly 4,900 tokens — and the
# question is almost always "who is worst", which the busiest few answer just
# as well for a fifteenth of the cost.
DEFAULT_AGENT_BREAKDOWN = 10
