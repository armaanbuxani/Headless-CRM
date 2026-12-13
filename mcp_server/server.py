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
from datetime import UTC, datetime
from typing import Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from mcp_server import api
from mcp_server.constants import (
    API_KEY_VAR,
    API_URL_VAR,
    DEFAULT_AGENT_BREAKDOWN,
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


@mcp.tool()
async def get_stats(
    since: str | None = None,
    until: str | None = None,
    agents: int = DEFAULT_AGENT_BREAKDOWN,
    rank_by: Literal['backlog', 'window'] = 'backlog',
) -> dict[str, object]:
    """How the agency is doing: counts, not lists of clients.

    Use this for "how many" questions — the size of the backlog, how many
    leads came in, which agents are sitting on the most. For *which* clients,
    use `list_clients`: counting the rows it returns is both slower and wrong,
    because it pages and never reports a total.

    Three kinds of number come back and they answer different questions.
    Anything named `arrived_in_window` counts leads created inside the window.
    Anything named `uncontacted_in_window` counts the ones that arrived inside
    it and have still not been contacted — how much of the window's own work
    is outstanding. Anything named `uncontacted_now` is the whole backlog as
    it stands at this moment and ignores the window entirely, so an
    eighteen-month-old lead nobody has called still counts.

    The difference matters: a backlog built up over two years is a different
    problem from failing to answer this week's leads, and the two numbers can
    differ by an order of magnitude. `uncontacted_in_window` is not derivable
    from the other two — do not try to subtract them.

    Args:
        since: ISO-8601 timestamp. Arrival counts start here. Left out, the
            CRM uses its own default and tells you in `since` what it chose.
        until: ISO-8601 timestamp. Arrival counts stop here. Open-ended by
            default, which means leads that arrived minutes ago are counted
            as unanswered — fair for a total, unfair for a rate. Set it back
            an hour or a day when comparing how well people are responding.
        agents: How many agents to include in the breakdown. The CRM holds a
            few hundred; sending them all is large and rarely what was
            wanted. Raise it if the agent you care about is not listed, or
            set it high to get everyone.
        rank_by: Which figure orders the agent list. "backlog" is the
            standing pile and answers "who is furthest behind overall".
            "window" is this window's unanswered leads and answers "who is
            dropping the work coming in now". They give different people:
            an agent handed far more leads than anyone else can top the
            backlog while answering a normal share of them.

    `by_agent` is the first `agents` of them in `rank_by` order, and
    `agents_total` says how many exist — so a short list is not mistaken for the whole agency. Every
    other figure is complete and counted by the database, including
    `unassigned`, which holds any leads belonging to nobody.
    """
    window = {name: value for name, value in
              (('since', since), ('until', until)) if value}

    stats = await api.get('/stats', window or None)

    # Sorted on the name as well, so agents holding the same number come back
    # in the same order every time rather than however the rows arrived.
    figure = 'uncontacted_now' if rank_by == 'backlog' else 'uncontacted_in_window'
    ranked = sorted(
        stats['by_agent'],
        key=lambda agent: (-agent[figure], agent['name']),
    )

    return {
        **stats,
        'by_agent': ranked[:max(0, agents)],
        'agents_shown': len(ranked[:max(0, agents)]),
        'agents_total': len(ranked),
    }


@mcp.tool()
async def log_activity(
    client_id: str,
    type: Literal['PHONE_CALL', 'MESSAGE', 'MEETING', 'NOTE'],
    title: str | None = None,
    body: str | None = None,
    occurred_at: str | None = None,
    performed_by: int | None = None,
) -> dict[str, object]:
    """Record something that happened with a client, on their timeline.

    Each call writes one entry. Calling it twice writes two — there is no
    deduplication, so do not repeat a call to be sure it landed; read the
    client back instead.

    Logging a phone call, message or meeting means somebody has now been in
    touch, so a client who was an uncontacted lead stops being one and drops
    out of the lead inbox. A note does not do this: a note is something
    recorded *about* a client rather than said *to* them, and a lead you have
    only made notes about is still waiting to hear from you.

    Args:
        client_id: The client's id, a UUID, from any other tool's results.
        type: What happened. PHONE_CALL, MESSAGE and MEETING are contact and
            retire a lead; NOTE is an internal record and does not.
        title: A short line for the timeline. Left out, it falls back to the
            name of the type.
        body: Anything worth keeping in full — what was discussed, what was
            agreed.
        occurred_at: ISO-8601 timestamp of when it happened. Defaults to now.
            Use it for a call being written up later, or a meeting booked for
            a date in the future.
        performed_by: The id of the agent who did it, if that is known. Leave
            it out rather than guessing: this field records who made the call,
            and a guess in it is worse than a blank.

    Returns the entry that was written, and the client as they now stand —
    `uncontacted` and `last_activity_at` — so the effect of the write is
    visible without asking again.
    """
    activity = await api.post('/activities', {
        'client': client_id,
        'type': type,
        'title': title or '',
        'body': body or '',
        'occurred_at': occurred_at or datetime.now(UTC).isoformat(),
        'performed_by': performed_by,
    })

    try:
        client = await api.get(f'/clients/{client_id}', {'activities': 0})
    except ToolError as unreadable:
        # The entry exists. Reporting a failure here would invite the model to
        # try again and log the same call twice, which is the one mistake this
        # tool cannot take back.
        return {
            'activity': activity,
            'client': None,
            'note': (
                'The entry was written. The client could not be read back '
                f'afterwards, so their current state is unknown: {unreadable}'
            ),
        }

    return {
        'activity': activity,
        'client': {
            'id': client['id'],
            'name': client['name'],
            'uncontacted': client['uncontacted'],
            'last_activity_at': client['last_activity_at'],
        },
    }


if __name__ == '__main__':
    # No transport argument: stdio is the default, and the host owns the
    # process lifecycle.
    mcp.run()
