"""Timing the five queries the API really asks.

Two rules, stated here rather than left implicit, because a before/after table
built without them is worthless:

Warm cache. Every query is run seven times and the first two are thrown away,
so the rows are already in memory by the time anything is recorded. That is
what a running server mostly sees. Timing the "before" cold and the "after"
warm would invent a tenfold improvement out of nothing.

Median, not best or mean. The best run flatters, the mean follows one fluke.

The SQL is written to match what DRF actually emits — including the LIMIT 21,
which is the page size plus the one extra row the cursor paginator reads to
find out whether there is a next page. Measuring a slightly different query
from the one the endpoint runs would optimise the wrong thing.
"""

import statistics
import time
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import connection
from django.utils import timezone

RUNS = 7
DISCARDED = 2

# DRF's default page size, plus the extra row it reads to know if there is more.
PAGE = 21

# Far enough back that the range is a meaningful slice of the two years, near
# enough that it is a question somebody would actually ask.
FIREHOSE_DAYS = 270

FIREHOSE_TYPE = 'MESSAGE'
SEARCH_TERM = 'Hassan'


@dataclass(frozen=True)
class Query:
    """One endpoint's SQL, and why it is in the set."""

    key: str
    label: str
    sql: str
    params: tuple
    note: str


@dataclass
class Result:
    key: str
    label: str
    note: str
    sql: str
    median_ms: float
    runs_ms: list
    rows: int
    node: str
    shared_hit: int
    shared_read: int
    plan: dict = field(repr=False, default_factory=dict)


def _scalar(sql):
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return cursor.fetchone()[0]


def build_queries():
    """The five, with their parameters found in the data rather than hardcoded.

    The busiest client and the busiest agent are looked up each time so the set
    still works against a re-seed, or against a smaller database.
    """
    busiest_client = _scalar(
        'SELECT client_id FROM crm_activity '
        'GROUP BY client_id ORDER BY count(*) DESC LIMIT 1'
    )
    busiest_agent = _scalar(
        'SELECT owner_id FROM crm_client WHERE owner_id IS NOT NULL '
        'GROUP BY owner_id ORDER BY count(*) DESC LIMIT 1'
    )
    since = timezone.now() - timedelta(days=FIREHOSE_DAYS)

    return (
        Query(
            'Q1',
            'agency-wide lead inbox',
            'SELECT * FROM crm_client WHERE uncontacted = true '
            f'ORDER BY created_at DESC LIMIT {PAGE}',
            (),
            'What the Phase 4 widget asks. ~20k rows hiding in a million, and '
            'nothing indexed points at them.',
        ),
        Query(
            'Q2',
            'activity firehose',
            'SELECT * FROM crm_activity WHERE type = %s AND occurred_at >= %s '
            f'ORDER BY occurred_at DESC LIMIT {PAGE}',
            (FIREHOSE_TYPE, since),
            'Neither the type nor the date is indexed, over 5.3M rows. Expected '
            'to be the headline.',
        ),
        Query(
            'Q3',
            'whale timeline',
            'SELECT * FROM crm_activity WHERE client_id = %s '
            f'ORDER BY occurred_at DESC LIMIT {PAGE}',
            (busiest_client,),
            'The FK index already exists, so this is a sort problem, not a scan '
            'problem — the other half of the subject.',
        ),
        Query(
            'Q4',
            'per-agent inbox',
            'SELECT * FROM crm_client WHERE uncontacted = true AND owner_id = %s '
            f'ORDER BY created_at DESC LIMIT {PAGE}',
            (busiest_agent,),
            'Asked as the top producer, whose book is the biggest. Finding the '
            'book is easy; sifting it is the work.',
        ),
        Query(
            'Q5',
            'name search',
            'SELECT * FROM crm_client WHERE UPPER(name::text) LIKE UPPER(%s) '
            f'ORDER BY created_at DESC LIMIT {PAGE}',
            (f'%{SEARCH_TERM}%',),
            'No index can serve a match in the middle of a string. Expected to '
            'stay slow and be declined with a reason.',
        ),
    )


def _time(query):
    """Run it RUNS times, discard the first DISCARDED, return every timing."""
    timings = []
    rows = 0
    with connection.cursor() as cursor:
        for _ in range(RUNS):
            started = time.perf_counter()
            cursor.execute(query.sql, query.params)
            fetched = cursor.fetchall()
            timings.append((time.perf_counter() - started) * 1000)
            rows = len(fetched)
    return timings, rows


def _shape(root):
    """How the query found its rows, in words.

    The root node is always Limit, which says nothing. What matters is whether
    the rows were found by reading the whole table or by going through an
    index, and whether they then had to be sorted — a sort at the top means
    the rows came back in the wrong order and had to be rearranged.
    """
    nodes, stack = [], [root]
    while stack:
        node = stack.pop()
        nodes.append(node)
        stack.extend(node.get('Plans', []))

    types = {node['Node Type'] for node in nodes}
    if 'Seq Scan' in types:
        shape = 'full table read'
    elif types & {'Bitmap Heap Scan', 'Index Scan', 'Index Only Scan'}:
        shape = 'index lookup'
    else:
        shape = root['Node Type'].lower()

    if types & {'Gather', 'Gather Merge'}:
        shape = 'parallel ' + shape
    if 'Sort' in types:
        shape += ' + sort'
    return shape


def _plan(query):
    """One extra run under EXPLAIN, for the plan 3.3 reads and the cache state.

    Separate from the timed runs because EXPLAIN ANALYZE adds its own
    measurement overhead — it is here for the shape of the answer, never for
    the number.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            f'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {query.sql}', query.params
        )
        explained = cursor.fetchone()[0]
    return explained[0] if isinstance(explained, list) else explained


def run(queries=None, progress=None):
    """Time every query and return the results in order."""
    results = []
    for query in queries or build_queries():
        if progress is not None:
            progress(query)

        timings, rows = _time(query)
        kept = timings[DISCARDED:]
        explained = _plan(query)
        root = explained['Plan']

        results.append(Result(
            key=query.key,
            label=query.label,
            note=query.note,
            sql=query.sql,
            median_ms=statistics.median(kept),
            runs_ms=[round(value, 2) for value in timings],
            rows=rows,
            node=_shape(root),
            shared_hit=root.get('Shared Hit Blocks', 0),
            shared_read=root.get('Shared Read Blocks', 0),
            plan=explained,
        ))
    return results
