"""MCP server for the Headless CRM.

An AI agent has no hands: the only way it can use a CRM is through the API.
This server is the door. It holds a bearer key and speaks HTTP, exactly like
the widget does, and Django is not installed beside it — so there is no
database to reach even by accident.
"""

import logging
import os
import sys

from mcp.server import MCPServer

from mcp_server.constants import API_KEY_VAR, API_URL_VAR, SERVER_NAME, SERVER_VERSION

# Over stdio, stdout carries the JSON-RPC frames. Every byte of logging goes
# to stderr, where it cannot corrupt the wire.
logging.basicConfig(level=logging.INFO, stream=sys.stderr)

mcp = MCPServer(SERVER_NAME, version=SERVER_VERSION)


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


if __name__ == '__main__':
    # No transport argument: stdio is the default, and the host owns the
    # process lifecycle.
    mcp.run()
