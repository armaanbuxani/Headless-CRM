# Headless CRM

An API-first lead engine. Leads arrive from anywhere in any format and become one clean
record that three different clients read and write equally: a dashboard, a widget embedded
in someone else's website, and an AI agent over MCP.

Same engine, three clients, no backend changes between them.

> Work in progress.

## The problem

## Architecture

## Benchmarks

## Architecture decisions

## What I cut, and why

## Quickstart

```bash
cp .env.example .env          # fill in DJANGO_SECRET_KEY
docker compose up -d
docker compose exec web python manage.py migrate
```

The API is on http://localhost:8000, its schema on `/v1/docs`.

Seeding is optional and slow at the default size — `manage.py seed_demo --clients 5000`
is plenty to see the widget working.

### The embedded widget

`demo/demo-host.html` is a fake estate agency intranet, served separately on
http://localhost:8080 so that it is a genuinely different origin from the API. Issue the
widget a read-only key and paste it in:

```bash
docker compose exec web python manage.py create_api_key \
  --name "Widget — agency intranet" --scope READ
```

The key is printed once. Paste it into `data-key` in `demo/demo-host.html`, replacing
`PASTE_READ_KEY_HERE`, and keep a copy in `WIDGET_API_KEY` in your `.env`. Keys are stored
as hashes against your own database, so the one in this repo's history would be no use to
you even if there were one.

Then open http://localhost:8080 and use the **Host CSS** toggle at the bottom of the page:
the agency's stylesheet turns hostile and the widget, sealed in a shadow root, does not
move.
