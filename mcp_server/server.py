"""MCP server for the Headless CRM.

An AI agent has no hands: the only way it can use a CRM is through the API.
This server is the door. It holds a bearer key and speaks HTTP, exactly like
the widget does, and Django is not installed beside it — so there is no
database to reach even by accident.
"""

import logging
import os
import sys
from contextlib import asynccontextmanager

from mcp.server import MCPServer

from mcp_server import api
from mcp_server.constants import (
    API_KEY_VAR,
    API_URL_VAR,
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    SERVER_NAME,
    SERVER_VERSION,
)

# Over stdio, stdout carries the JSON-RPC frames. Every byte of logging goes
# to stderr, where it cannot corrupt the wire.
logging.basicConfig(level=logging.INFO, stream=sys.stderr)

@asynccontextmanager
async def lifespan(_server):
    """Let go of the CRM connections when the host ends the session."""
    try:
        yield None
    finally:
        await api.close_client()


mcp = MCPServer(SERVER_NAME, version=SERVER_VERSION, lifespan=lifespan)


@mcp.tool()
def ping() -> dict[str, object]:
    """Report how this server is configured. Makes no call to the CRM.

    Answers the question a mistyped config block raises: did the server get
    the address and the key it was meant to get?
    """
    return {
        'server': SERVER_NAME,
        'version': SERVER_VERSION,
        'api_url': os.environ.get(API_URL_VAR, ''),
        'api_key_loaded': bool(os.environ.get(API_KEY_VAR)),
    }


@mcp.tool()
async def list_clients(
    uncontacted: bool | None = None,
    source: str | None = None,
    owner_id: int | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    cursor: str | None = None,
) -> dict[str, object]:
    """List clients in the CRM, newest first.

    Every filter is optional and they combine. Leave them all out to see the
    most recent clients of any kind.

    Args:
        uncontacted: True for leads nobody has spoken to yet, False for those
            already contacted. A "lead" is simply a client with this set.
        source: Where the lead came from, as the slug stamped at ingest —
            for example "bayut", "property_finder" or "website".
        owner_id: The id of the agent who holds the client. Ids come from the
            agent directory; this does not accept a name.
        since: ISO-8601 timestamp. Only clients created at or after it.
        until: ISO-8601 timestamp. Only clients created at or before it. Use
            it with `since` to ask about a single day or a date range.
        limit: How many to return in one call. A value above the server's
            maximum is quietly reduced to it rather than refused.
        cursor: The next_cursor from a previous call, to continue a list.

    Returns a dict with `clients` and `next_cursor`. A next_cursor that is not
    null means more clients match than were returned — pass it back to see the
    next page, or narrow the filters instead. There is no total: the CRM pages
    by cursor precisely so that it never has to count a million rows.
    """
    params: dict[str, object] = {'limit': max(1, min(limit, MAX_PAGE_SIZE))}
    if uncontacted is not None:
        params['uncontacted'] = str(uncontacted).lower()
    if source is not None:
        params['source'] = source
    if owner_id is not None:
        params['owner'] = owner_id
    if since is not None:
        params['created_after'] = since
    if until is not None:
        params['created_before'] = until
    if cursor is not None:
        params['cursor'] = cursor

    page = await api.get('/clients', params)

    return {
        'clients': page['results'],
        'next_cursor': api.cursor_from(page.get('next')),
    }


if __name__ == '__main__':
    # No transport argument: stdio is the default, and the host owns the
    # process lifecycle.
    mcp.run()
