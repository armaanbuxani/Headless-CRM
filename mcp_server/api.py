"""The one place that knows how to reach the CRM.

Every tool goes through here, so there is a single answer to what a failure
means. Without that, the fifth tool written is the one that reports a rejected
key as "something went wrong" and sends somebody looking in the wrong place.

This module talks HTTP and nothing else. There is no database connection to
fall back on, and no Django in this image to open one with.
"""

import logging
import os
from urllib.parse import parse_qs, urlsplit

import httpx2
from mcp.server.mcpserver.exceptions import ToolError

from mcp_server.constants import (
    API_KEY_VAR,
    API_URL_VAR,
    MAX_PAGE_SIZE,
    REQUEST_TIMEOUT_SECONDS,
)

logger = logging.getLogger(__name__)

_client: httpx2.AsyncClient | None = None


def _base_url():
    return os.environ.get(API_URL_VAR, '').rstrip('/')


def get_client():
    """The shared client, made on first use.

    One client rather than one per call, so connections are reused. It is a
    module-level singleton rather than something handed to each tool, which
    keeps the HTTP layer out of every tool's signature.
    """
    global _client
    if _client is None:
        _client = httpx2.AsyncClient(
            base_url=_base_url(),
            timeout=REQUEST_TIMEOUT_SECONDS,
            headers={'Authorization': f'Bearer {os.environ.get(API_KEY_VAR, "")}'},
        )
    return _client


async def close_client():
    """Let go of the connections when the host ends the session."""
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def _detail_of(response):
    """The API's own explanation, if it gave one in JSON.

    A body that is not JSON is an HTML error page, and passing three hundred
    characters of Django's debug template into a model's context tells it
    nothing while costing it plenty.
    """
    try:
        body = response.json()
    except ValueError:
        return 'no machine-readable detail was given'
    if isinstance(body, dict) and 'detail' in body:
        return str(body['detail'])
    return str(body)[:300]


def _explain(response):
    """Turn a refusal into a sentence somebody can act on.

    A rejected key, a key that is merely too narrow, and a CRM that is not
    answering have three different fixes. Collapsing them into one message
    leaves the model to guess which — and then to act on the guess.

    The key itself never appears here, including in the 401 that is about it.
    """
    if response.status_code == 401:
        return (
            'The CRM rejected the API key. It is missing, mistyped or revoked — '
            'check CRM_API_KEY in the environment the server was started with.'
        )
    if response.status_code == 403:
        return (
            'The CRM refused this request because the API key is not allowed to '
            f'make it: {_detail_of(response)}. A different scope is needed.'
        )
    if response.status_code == 404:
        return 'The CRM has no record at that address.'
    if response.status_code == 400:
        return f'The CRM rejected the request as invalid: {_detail_of(response)}'
    return (
        f'The CRM returned an unexpected status {response.status_code}. '
        'This is a fault at the CRM rather than a problem with the request.'
    )


async def get(path, params=None):
    """GET a path under /v1 and hand back the decoded body.

    Nothing is retried here. The caller is a model that can decide to ask
    again, and a silent retry turns one request into two — which stops being
    academic as soon as a tool writes something.
    """
    if not _base_url():
        raise ToolError(
            f'This server has no CRM address configured. Set {API_URL_VAR} in '
            'the environment it is started with.'
        )

    try:
        response = await get_client().get(path, params=params or {})
    except httpx2.TimeoutException:
        raise ToolError(
            f'The CRM did not answer within {REQUEST_TIMEOUT_SECONDS:.0f} seconds. '
            'It may be starting up or under load.'
        ) from None
    except httpx2.RequestError as error:
        logger.warning('CRM unreachable: %s', error)
        raise ToolError(
            'The CRM could not be reached. It is not running, or this server '
            'cannot see it on the network.'
        ) from None

    if response.is_success:
        return response.json()

    raise ToolError(_explain(response))


def page_params(limit, cursor=None, **filters):
    """Query parameters for a list call, with the page size held in range.

    Filters are passed under the names the API uses, and the ones a caller
    left out are dropped — `None` means unspecified, while `False` is a filter
    in its own right and survives.
    """
    params = {'limit': max(1, min(limit, MAX_PAGE_SIZE))}
    if cursor is not None:
        params['cursor'] = cursor
    params.update({
        name: value for name, value in filters.items() if value is not None
    })
    return params


async def fetch_page(path, params=None):
    """A list endpoint's records, and a token for the next page if there is one.

    Every list tool wants the same two things out of a paginated response.
    Extracting them here rather than once per tool is the difference between
    one implementation and three that slowly stop agreeing.
    """
    page = await get(path, params)

    return page['results'], cursor_from(page.get('next'))


def cursor_from(url):
    """Pull the opaque cursor token out of a paginated `next` link.

    The API returns a whole URL, carrying an internal hostname that means
    nothing to a model and would be wrong if it ever tried to use it. The
    token is the only part worth passing back.
    """
    if not url:
        return None
    values = parse_qs(urlsplit(url).query).get('cursor')
    return values[0] if values else None
