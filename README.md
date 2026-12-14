# Headless CRM

Same engine, three clients, no backend changes between them: a webhook that takes leads from
any source in any shape, a widget living inside someone else's website, and an AI agent over
MCP. All three go through one API. None of them has a private channel to the database.

Django · DRF · PostgreSQL 16 · Docker Compose. Benchmarked at 1,000,000 clients and
5,591,961 activities.

I designed this system and made every decision in it: the data model, the order of operations
when a lead lands, which three indexes earn their cost and which slow query to leave alone,
where the AI belongs and where it would be a liability. The code was then written by AI
against those decisions, and each one is argued where it happens in
[Follow a lead through it](#follow-a-lead-through-it).

## Contents

- [The problem](#the-problem)
- [Architecture](#architecture)
- [Follow a lead through it](#follow-a-lead-through-it)
- [Performance](#performance)
- [What I didn't build, and why](#what-i-didnt-build-and-why)
- [Quickstart](#quickstart)

---

## The problem

One person enquires about one Dubai Marina listing through three portals. Here is what
arrives.

<table>
<tr><th>Bayut</th><th>Facebook Lead Ads</th><th>Typeform</th></tr>
<tr><td valign="top">

```json
{
  "enquirer": {
    "fullName": "Fatima Al-Rashid",
    "emailAddress": "fatima.r@example.ae",
    "mobileNo": "0501234567"
  },
  "propRef": "BY-88213",
  "enquiryType": "VIEWING_REQUEST",
  "receivedAt": "01-12-2026 14:32:11"
}
```

</td><td valign="top">

```json
{
  "leadgen_id": "1023948571",
  "created_time": "2026-12-01T14:32:11+0000",
  "field_data": [
    { "name": "full_name", "values": ["Fatima Al-Rashid"] },
    { "name": "phone_number", "values": ["00971501234567"] }
  ]
}
```

</td><td valign="top">

```json
{
  "form_response": {
    "submitted_at": "2026-12-01T14:32:11Z",
    "answers": [
      {
        "field": { "ref": "name_q" },
        "type": "text",
        "text": "Fatima Al-Rashid"
      },
      {
        "field": { "ref": "phone_q" },
        "type": "phone_number",
        "phone_number": "+971501234567"
      }
    ]
  }
}
```

</td></tr>
</table>

Nothing agrees. Not the nesting, not the field names, not the phone format, not even the
dates!

The usual answer is a parser per source.

The answer here is that a new source is **a row of configuration, not a branch in the code**.
An adapter is a `jsonb` lookup from destination field to a path into the payload:

```json
{
  "name": "enquirer.fullName",
  "email": "enquirer.emailAddress",
  "phone": "enquirer.mobileNo",
  "custom:Property ref": "propRef"
}
```

The path language has exactly three forms, because real payloads need all three and nothing
more:

| Form           | Example                                | For                    |
| -------------- | -------------------------------------- | ---------------------- |
| Dotted         | `enquirer.fullName`                    | ordinary nesting       |
| Array index    | `form_response.answers[0].text`        | positional arrays      |
| Match by field | `field_data[name=full_name].values[0]` | name/value pair arrays |

So connecting a fourth portal means saving one of these mappings by `POST /v1/adapters`
rather than writing a parser. No new code, nothing to redeploy, and it works the same whether
it is the fourth source or the fortieth.

---

## Architecture

```
                 ┌─────────────────────────────────────────────┐
                 │                 the engine                  │
                 │                                             │
                 │   /v1/ingest/{slug}   payload → LeadEvent   │
                 │   /v1/clients         leads and contacts    │
                 │   /v1/activities      append-only timeline  │
                 │   /v1/adapters        mapping as config     │
                 │   /v1/stats           agency and per agent  │
                 │                                             │
                 │   Django · DRF · PostgreSQL 16              │
                 └──────────────────────┬──────────────────────┘
                                        │
                      one door: bearer token in a header,
                           scoped and revocable
                                        │
         ┌──────────────────────────────┼──────────────────────────────┐
         │                              │                              │
  ┌──────┴───────┐              ┌───────┴──────┐              ┌────────┴───────┐
  │   webhook    │              │    widget    │              │   MCP agent    │
  │              │              │              │              │                │
  │ INGEST scope │              │  READ scope  │              │  WRITE scope   │
  │              │              │              │              │                │
  │ four portals │              │ someone      │              │ Claude,        │
  │ delivering   │              │ else's       │              │ six tools over │
  │ leads        │              │ website      │              │ stdio          │
  └──────────────┘              └──────────────┘              └────────────────┘
```

Three things about this picture are the design.

**There is no second path to the data.** The widget cannot reach Postgres. Neither can the
agent. Both call the same `/v1/` endpoints over HTTP with a bearer key, and neither holds
database credentials. If an integration can quietly reach the database, headless is a claim
instead of a property.

**One way in, and keys that do one job.** A bearer token goes in an `Authorization` header,
never in a URL. URLs end up in access logs, browser history and referrer headers. Every key
has a scope, is stored as a SHA-256 hash, and can be revoked on its own. The widget's key is
`READ`, so a key pasted into a page we do not control cannot write. A portal's key is
`INGEST`, so it can deliver leads but cannot read the client list.

**One name per concept.** `phone` is `phone` in the REST API, the webhook mapping, the widget
and the MCP tools. A field that changes name at a boundary costs somebody an afternoon every
time.

## Follow a lead through it

Five stages, in the order they happen.

### Mapping a new source

Post one sample payload to `/v1/adapters/suggest`. A model proposes the mapping: destination,
path, confidence, and one line of reasoning. Two guards sit around it.

**Every path is resolved against the sample first.** Paths that resolve to nothing are
dropped from the mapping and returned with the reason. A hallucinated path saved into
configuration causes silent data loss on every webhook after it.

**Saving is a separate call.** A path can resolve correctly and still mean the wrong thing:
a listing's asking price is not the enquirer's budget. No validator catches that, so a person
approves it.

The model runs once, at setup. Ingest is deterministic configuration afterwards. A webhook
waiting on a model call times out.

### Receiving a lead

```http
POST /v1/ingest/bayut
Authorization: Bearer <INGEST key>
```

1. **Raw `LeadEvent` written and committed on its own**
2. Duplicate check against a canonicalised fingerprint
3. Mapping applied
4. Phone normalised to E.164, so `0501234567` becomes `+971501234567`
5. `Client` created, `uncontacted = true`
6. Round-robin assignment to an agent
7. `STATUS_CHANGE` and `ASSIGNMENT` activities written

Step 1 commits before anything that can fail has run. If the adapter throws, the payload is
on disk, the event is parked with the reason, and the response is still accepted. A retry
would fail the same way.

Leads with no name, no email and no readable phone number are parked rather than created.

### Replaying a bad mapping

The payload is stored before any rule touches it, so a wrong rule is fixable after the fact.
Most CRMs cannot do this: the parser keeps what it understood and discards the rest.

```http
PATCH /v1/adapters/bayut           # fix the rule
POST  /v1/lead-events/{id}/replay  # rebuild from the stored payload
```

Replay re-runs the current mapping over the stored payload. It overwrites the mapped fields
and nothing else. The owner, `uncontacted`, and anything an agent has touched are left alone,
so a replay cannot reassign a lead somebody already called.

### The widget

One script tag, on a page with no database and no credential beyond a read-only key.

```html
<script
  src="https://crm.example.ae/static/widget.js"
  data-key="pk_read_..."
  data-limit="6"
></script>
```

![The lead inbox widget embedded in a fake estate agency intranet](docs/images/widget-in-host-page.png)

The real widget on the demo host page, under NEW ENQUIRIES. 10 KB of vanilla JavaScript in a
shadow root, so the agency's stylesheet cannot reach in and the widget's cannot leak out. The
demo page has a toggle that turns its CSS hostile, and the widget does not move. The key is
`READ` scoped and cannot write. A failed poll shows nothing rather than stale rows, and never
throws into the host page.

The host page has no database access, so live leads there are only possible through the API.

### The agent

Six tools over stdio:

| Tool             |                                                                |
| ---------------- | -------------------------------------------------------------- |
| `list_clients`   | filter by uncontacted, source, owner, date window              |
| `get_client`     | one client with a bounded timeline and an exact activity count |
| `search_clients` | one box across name, phone and email, in any format            |
| `list_agents`    | the directory, so names resolve to ids                         |
| `get_stats`      | agency totals, per agent and per source                        |
| `log_activity`   | the write path                                                 |

Same door as the widget: bearer key, scoped, no database access. A `READ` key gets
`log_activity` refused by the API.

Logging a call clears `uncontacted`, sets `last_activity_at` and writes a status change. The
row leaves the widget on its next poll, within fifteen seconds.

![A Claude session answering a question about this week's leads through the MCP tools](docs/images/mcp-session.png)

A session started in an empty directory, with no access to this repository and no tools but
the CRM's. The numbers come from two tool calls against the running API.

## Performance

1,000,000 clients and 5,591,961 activities. PostgreSQL 16 on Docker defaults, warm cache,
`ANALYZE` first, median of five runs. Three indexes, added one at a time.

| Query                  | Index                                          | Before   | After       | Pages read  |
| ---------------------- | ---------------------------------------------- | -------- | ----------- | ----------- |
| Agency-wide lead inbox | `Client(-created_at) WHERE uncontacted`        | 27.6 ms  | **0.10 ms** | 19,882 → 23 |
| Activity firehose      | `Activity(type, -occurred_at)`                 | 132.2 ms | **0.10 ms** | 91,096 → 24 |
| One agent's inbox      | `Client(owner, -created_at) WHERE uncontacted` | 8.8 ms   | **0.11 ms** | 15,843 → 23 |

**The trade:** writes 208 s → 270 s, +30%, and 196 MB of disk, about 15% on top of a 1,457 MB
database. Worth it where a lead is written once and read constantly. On a write-heavy table
queried once a quarter, the same three indexes would be the wrong call.

## What I didn't build, and why

**No dashboard.** The widget is the only interface, and it is deliberately one list. A real
dashboard needs session auth, a login and a frontend, and it would prove nothing the embedded
widget does not already prove.

**No cross-source deduplication.** A repeat delivery from the same portal is caught by a
fingerprint; the same person arriving through Bayut and through Typeform becomes two records.
Fuzzy matching on names and phone numbers merges two real people on a bad day, and a wrong
merge cannot be undone, but a duplicate can.

**No rule-based lead distribution.** Assignment is round-robin by longest wait. Routing by
source, price band or territory is the second thing every agency asks for, and it is a rules
engine: configurable, auditable, and something you have to explain when a lead lands on the
wrong desk.

**No transforms in the mapping language.** It points at data; it cannot change it. A source
sending `firstName` and `lastName` separately cannot be joined into one `name`, and an unusual
date format cannot be reformatted.

**No queue in front of ingest.** Postgres is the queue: the payload is committed before
anything that can fail has run. Kafka would buy throughput this does not need, and add a
system to run, monitor and explain.

**No trigram index on name search, and no fourth index for the stats aggregate.** Both were
measured and both were declined, with the measurement written down rather than the intention.
[Performance](#performance) has the numbers.

**No multi-tenancy.** One database, one agency. This is because the architecture resists a second
one, but because this is a piece about headless and AI. The path to it is ordinary and was costed before it was skipped: a tenant key on seven models, every query filtered, `ApiKey` becoming the isolation boundary rather than only a permission, and a leading tenant column on the three indexes, which would want re-measuring.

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
