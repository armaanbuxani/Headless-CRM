"""Deciding which agent has to ring this person.

Round-robin, read from the clients themselves rather than from the timeline:
the agent whose newest lead is oldest goes next, and an agent who has never
had one goes first. No counter to maintain, and it corrects itself when
somebody joins or leaves the team.
"""

from django.contrib.auth.models import User
from django.db.models import F, Max

from crm.constants import AGENTS_GROUP_NAME


def agent_pool():
    """Active members of the Agents group.

    A group rather than every active user, so the admin account is never
    handed a lead.
    """
    return User.objects.filter(
        is_active=True,
        groups__name=AGENTS_GROUP_NAME,
    )


def next_agent():
    """The agent who has gone longest without a lead, or None if there are none.

    Returning None is an ordinary outcome, not an error: an unassigned lead is
    a problem, a refused one is a disaster.

    Must run inside a transaction. The candidates are locked first so two leads
    arriving in the same instant cannot both pick the same person — Postgres
    refuses to lock and aggregate in one query, so that is a separate
    statement whose result is thrown away. The lock is what matters.
    """
    list(
        agent_pool()
        .select_for_update(of=('self',))
        .order_by('pk')
        .values_list('pk', flat=True)
    )

    return (
        agent_pool()
        .annotate(last_lead=Max('clients__created_at'))
        .order_by(F('last_lead').asc(nulls_first=True), 'pk')
        .first()
    )
