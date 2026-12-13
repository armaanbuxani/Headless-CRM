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
    DEFAULT_TIMELINE_LENGTH,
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
        owner_id: The id of the agent who holds the client. Call `list_agents`
            with a name to find the id; this does not accept a name itself.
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
    clients, next_cursor = await api.fetch_page('/clients', api.page_params(
        limit,
        cursor,
        uncontacted=None if uncontacted is None else str(uncontacted).lower(),
        source=source,
        owner=owner_id,
        created_after=since,
        created_before=until,
    ))

    return {'clients': clients, 'next_cursor': next_cursor}


@mcp.tool()
async def get_client(
    client_id: str,
    timeline_limit: int = DEFAULT_TIMELINE_LENGTH,
) -> dict[str, object]:
    """One client in full, with the most recent part of their timeline.

    Use this after `list_clients` or `search_clients` has given you an id, to
    answer questions about one person's history rather than about the list.

    Args:
        client_id: The client's id, a UUID. This is the `id` field from any
            other tool's results — not a name, and not a phone number.
        timeline_limit: How many of the most recent timeline entries to
            include. A value above the server's maximum is reduced to it, and
            0 returns the record with no timeline at all.

    The returned record includes `activity_count`, the true number of entries
    on the timeline — compare it with the length of `activities` to see how
    much history was left out. The rest of it can be read through the CRM's
    own activities endpoint, which pages.
    """
    return await api.get(
        f'/clients/{client_id}',
        {'activities': max(0, timeline_limit)},
    )


@mcp.tool()
async def search_clients(
    query: str,
    limit: int = DEFAULT_PAGE_SIZE,
    cursor: str | None = None,
) -> dict[str, object]:
    """Find clients by name, phone number or email address, newest first.

    One box: whatever is given is matched against all three. A phone number
    works in any format — 0564461617, +971 56 446 1617 and 564461617 all find
    the same record.

    Names are not identifiers in this CRM. It holds a million clients and
    hundreds of them share a full name, so a name search routinely returns
    many different people rather than one person several times. When the
    results are ambiguous, ask for a phone number or an email address rather
    than picking a row — those identify somebody, and a name does not.

    This searches clients, the people the agency sells to. It does not search
    staff: if the name might belong to an agent who holds clients, use
    `list_agents` instead, and ask which was meant when it is not obvious.

    Args:
        query: Part of a name or email, or a phone number in any format.
        limit: How many to return in one call. A value above the server's
            maximum is quietly reduced to it.
        cursor: The next_cursor from a previous call, to continue a search.

    Returns `clients` and `next_cursor`, the same shape as `list_clients`.
    """
    clients, next_cursor = await api.fetch_page(
        '/clients', api.page_params(limit, cursor, q=query)
    )

    return {'clients': clients, 'next_cursor': next_cursor}


@mcp.tool()
async def list_agents(
    name: str | None = None,
    limit: int = DEFAULT_PAGE_SIZE,
    cursor: str | None = None,
) -> dict[str, object]:
    """The agency's own staff — the agents who hold clients — by id and name.

    This is where an `owner_id` comes from. To answer "what is assigned to
    Farah", call this with name="Farah" first, then pass the id you get back
    to `list_clients` as `owner_id`.

    These are staff, not clients. A bare name in a question may mean either,
    and the two are different questions: "what is assigned to X" is about an
    agent, "tell me about X" is usually about a client. When it is genuinely
    unclear, look here first — the directory is small — and ask rather than
    assuming.

    If several agents match, say so and ask which one is meant rather than
    choosing. Given names repeat across an agency of this size, so a search
    for a first name alone will often match several people, and picking one
    silently answers a different question than the one that was asked. An
    empty result means no agent by that name, which is an answer rather than
    a failure.

    Args:
        name: Any part of an agent's name, matched without regard to case.
            Leave it out to list the whole directory.
        limit: How many to return in one call. A value above the server's
            maximum is quietly reduced to it.
        cursor: The next_cursor from a previous call, to continue the list.

    Returns `agents` and `next_cursor`.
    """
    agents, next_cursor = await api.fetch_page(
        '/agents', api.page_params(limit, cursor, name=name)
    )

    return {'agents': agents, 'next_cursor': next_cursor}


if __name__ == '__main__':
    # No transport argument: stdio is the default, and the host owns the
    # process lifecycle.
    mcp.run()
