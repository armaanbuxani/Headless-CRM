"""Counts for the agency, computed in Postgres.

Nothing in this module returns rows. That is the whole reason the endpoint
exists: answering "how many uncontacted leads does each agent hold" by fetching
twenty thousand clients and adding them up in Python is slow, expensive and
pointless when `GROUP BY` is right there — and the partial index added in
Phase 3 covers exactly this shape.

Two different kinds of number live here and they are never mixed silently.
Arrivals are counted inside a window; the uncontacted backlog is counted as it
stands right now. A caller that cannot tell which is which will eventually
report one as the other.
"""

from datetime import timedelta

from django.contrib.auth.models import User
from django.db.models import Count, Q
from django.utils import timezone

from crm.constants import AGENTS_GROUP_NAME, STATS_DEFAULT_WINDOW_DAYS
from crm.models import Client


def resolve_window(since):
    """Settle on a start time, whether or not the caller named one."""
    if since is not None:
        return since
    return timezone.now() - timedelta(days=STATS_DEFAULT_WINDOW_DAYS)


def collect_stats(since=None, until=None):
    """Arrivals in the window, the backlog as it stands, and both split up.

    Every agent appears in `by_agent`, including the ones holding nothing, and
    clients with no owner are counted under `unassigned` rather than dropped.
    A breakdown that does not add up to the total printed beside it is worse
    than no breakdown at all.
    """
    since = resolve_window(since)

    arrived = Q(created_at__gte=since)
    if until is not None:
        # Without an upper bound, every rate includes leads that arrived in
        # the last few minutes and have not had a chance to be answered, so
        # every agent looks worse than they are by roughly the same amount.
        arrived &= Q(created_at__lte=until)

    uncontacted = Q(uncontacted=True)

    # The overlap of the other two, and the only one of the three that says
    # whether the agency is keeping up. A standing backlog accumulated over
    # two years; this is how much of *this week's* work is still undone, and
    # it cannot be derived from the other two — the backlog is full of old
    # leads and the arrivals are full of ones answered immediately.
    arrived_and_waiting = arrived & uncontacted

    totals = Client.objects.aggregate(
        arrived_in_window=Count('id', filter=arrived),
        uncontacted_in_window=Count('id', filter=arrived_and_waiting),
        uncontacted_now=Count('id', filter=uncontacted),
    )

    counted = {
        row['owner']: row
        for row in Client.objects.values('owner').annotate(
            arrived_in_window=Count('id', filter=arrived),
            uncontacted_in_window=Count('id', filter=arrived_and_waiting),
            uncontacted_now=Count('id', filter=uncontacted),
        ).order_by()
    }

    # Everyone in the group, so an agent holding nothing still reports two
    # zeros — plus anyone who owns a client without being in the group. The
    # second half is what keeps the arithmetic true: a client assigned to a
    # user who was never an agent, or who has since been removed from the
    # group, is still assigned to somebody. Listing only group members would
    # count it in the headline and show it in neither breakdown.
    owners_with_clients = {owner for owner in counted if owner is not None}
    listed = User.objects.filter(
        Q(groups__name=AGENTS_GROUP_NAME) | Q(pk__in=owners_with_clients)
    ).distinct().order_by('username')

    by_agent = [
        {
            'id': agent.pk,
            'name': agent.get_full_name() or agent.username,
            'arrived_in_window': counted.get(agent.pk, {}).get('arrived_in_window', 0),
            'uncontacted_in_window':
                counted.get(agent.pk, {}).get('uncontacted_in_window', 0),
            'uncontacted_now': counted.get(agent.pk, {}).get('uncontacted_now', 0),
        }
        for agent in listed
    ]

    orphans = counted.get(None, {})
    unassigned = {
        'arrived_in_window': orphans.get('arrived_in_window', 0),
        'uncontacted_in_window': orphans.get('uncontacted_in_window', 0),
        'uncontacted_now': orphans.get('uncontacted_now', 0),
    }

    # This queryset is already narrowed to the window, so the second count
    # needs the uncontacted condition alone. Reusing the combined filter here
    # would report each source's entire standing backlog instead of this
    # week's — a number that looks plausible and is answering a question
    # nobody asked.
    by_source = [
        {
            'source': row['source'],
            'arrived_in_window': row['arrived_in_window'],
            'uncontacted_in_window': row['uncontacted_in_window'],
        }
        for row in Client.objects.filter(arrived)
        .values('source')
        .annotate(
            arrived_in_window=Count('id'),
            uncontacted_in_window=Count('id', filter=uncontacted),
        )
        .order_by('-arrived_in_window')
    ]

    return {
        'since': since,
        'until': until,
        'generated_at': timezone.now(),
        'arrived_in_window': totals['arrived_in_window'],
        'uncontacted_in_window': totals['uncontacted_in_window'],
        'uncontacted_now': totals['uncontacted_now'],
        'by_agent': by_agent,
        'unassigned': unassigned,
        'by_source': by_source,
    }
