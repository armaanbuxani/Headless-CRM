FROM python:3.12-slim

# Don't write .pyc files; send logs straight to the terminal unbuffered
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Only this package's dependencies. Django is deliberately absent: the server
# reaches the CRM over HTTP, and leaving Django out of the image makes that a
# property of the build rather than a promise.
COPY mcp_server/requirements.txt mcp_server/requirements.txt
RUN pip install --no-cache-dir -r mcp_server/requirements.txt

COPY mcp_server/ mcp_server/
