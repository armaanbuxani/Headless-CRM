FROM python:3.12-slim

# Don't write .pyc files; send logs straight to the terminal unbuffered
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install dependencies before copying the code, so Docker can reuse this
# layer whenever only the code has changed
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
