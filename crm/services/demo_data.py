"""Building a realistic back catalogue, straight into the tables.

Nothing here goes through the API, the adapters or the AI. An index does not
know how a row arrived, and the real ingest path deliberately handles one lead
at a time — it locks the agent rows so two simultaneous leads cannot be handed
to the same person. Correct for real traffic, useless for a million rows.

The shape is chosen to be defensible, never to flatter the benchmark.
"""

import random
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.db import reset_queries
from django.utils import timezone

from crm.constants import (
    AGENTS_GROUP_NAME,
    CONTACT_ACTIVITY_TYPES,
    SYSTEM_ACTIVITY_TYPES,
    ActivityType,
)
from crm.models import Activity, Client

# How far back the invented history runs.
HISTORY_DAYS = 730

# Fresh leads are rare, and they are recent. An 18-month-old lead still flagged
# uncontacted reads as a bug on screen rather than as a backlog.
UNCONTACTED_SHARE = 0.02
UNCONTACTED_WINDOW_DAYS = 45

# Somebody who left still owns their old book; nothing new lands on it.
DEPARTED_SILENCE_DAYS = 240

# Most conversations happen in the weeks after the enquiry and then stop.
CLUSTER_DAYS = 21

# How long a person might take to write up something that already happened.
# Only people: the system stamps its own entries as they occur.
LOG_DELAY_SECONDS = 2 * 86400

FOLLOW_UP_SHARE = 0.08
FOLLOW_UP_WINDOW_DAYS = 30


@dataclass(frozen=True)
class ClientTier:
    """A slice of the client base and how much history it carries.

    `ongoing` is the difference between a relationship and an enquiry: an
    active client is talked to across the whole two years, a dead lead has
    everything bunched up in the fortnight after it arrived.
    """

    name: str
    share: float
    min_activities: int
    max_activities: int
    ongoing: bool


CLIENT_TIERS = (
    ClientTier('one-and-done', 0.7048, 1, 2, ongoing=False),
    ClientTier('ordinary', 0.2500, 3, 10, ongoing=False),
    ClientTier('engaged', 0.0400, 10, 50, ongoing=False),
    ClientTier('active', 0.0050, 100, 200, ongoing=True),
    ClientTier('whale', 0.0002, 2000, 5000, ongoing=True),
)


@dataclass(frozen=True)
class AgentTier:
    """How much of the lead flow one kind of agent catches."""

    name: str
    share: float
    weight: float
    active: bool


AGENT_TIERS = (
    AgentTier('top producer', 0.02, 20.0, active=True),
    AgentTier('strong', 0.16, 5.0, active=True),
    AgentTier('ordinary', 0.60, 2.0, active=True),
    AgentTier('junior', 0.20, 0.8, active=True),
    AgentTier('departed', 0.02, 2.0, active=False),
)

SOURCE_WEIGHTS = {
    'bayut': 34,
    'property_finder': 28,
    'whatsapp': 22,
    'website': 16,
}

# The opening ASSIGNMENT is written for every client separately — this is the
# mix for everything that comes after it.
ACTIVITY_WEIGHTS = {
    ActivityType.MESSAGE: 34,
    ActivityType.PHONE_CALL: 24,
    ActivityType.NOTE: 14,
    ActivityType.CONTENT_MESSAGE: 10,
    ActivityType.MEETING: 7,
    ActivityType.CONTENT_FILE: 5,
    ActivityType.STATUS_CHANGE: 4,
    ActivityType.CONTENT_PAGE: 2,
}

ACTIVITY_TITLES = {
    ActivityType.ASSIGNMENT: 'Assigned to agent',
    ActivityType.MESSAGE: 'WhatsApp exchange',
    ActivityType.PHONE_CALL: 'Call about availability',
    ActivityType.NOTE: 'Note',
    ActivityType.CONTENT_MESSAGE: 'Listing sent',
    ActivityType.MEETING: 'Viewing',
    ActivityType.CONTENT_FILE: 'Brochure sent',
    ActivityType.STATUS_CHANGE: 'Status updated',
    ActivityType.CONTENT_PAGE: 'Shared property page',
}

# Only the two types that are genuinely written prose carry a body. Everything
# else stays empty, which keeps the table smaller than a production one would
# be — worth stating in the write-up rather than quietly benefiting from.
BODY_TYPES = frozenset({ActivityType.NOTE, ActivityType.MEETING})

BODY_SAMPLES = (
    'Budget confirmed, wants handover before the end of the quarter.',
    'Looking at two-bed units in Marina and JVC. Price sensitive.',
    'Investor, cash buyer, asked for yield figures on the whole building.',
    'Relocating in March. Needs something close to a school.',
    'Asked to be called back after Ramadan.',
)

FIRST_NAMES = (
    'Omar', 'Fatima', 'Rajesh', 'Priya', 'James', 'Sarah', 'Mohammed', 'Aisha',
    'Chen', 'Mei', 'Ivan', 'Olga', 'Daniel', 'Grace', 'Hassan', 'Layla',
    'Arjun', 'Divya', 'Thomas', 'Emma', 'Yusuf', 'Noor', 'Carlos', 'Maria',
    'Ahmed', 'Zainab', 'Vikram', 'Ananya', 'Oliver', 'Charlotte', 'Khalid',
    'Mariam', 'Sanjay', 'Kavya', 'Michael', 'Laura', 'Tariq', 'Huda', 'Pavel',
    'Irina', 'Joseph', 'Hannah', 'Bilal', 'Sana', 'Rohan', 'Nisha', 'William',
    'Sophie', 'Faisal', 'Rania', 'Amir', 'Dalia', 'Jose', 'Camila', 'Nikhil',
    'Pooja', 'Edward', 'Alice', 'Samir', 'Leena',
    'Adnan', 'Aditi', 'Alya', 'Anil', 'Antonio', 'Asma', 'Ayesha', 'Beatriz',
    'Benjamin', 'Catherine', 'Cheng', 'Clara', 'Damian', 'Deepak', 'Dmitri',
    'Elena', 'Elias', 'Esther', 'Ethan', 'Farid', 'Fiona', 'Gabriel', 'Gauri',
    'George', 'Hamza', 'Harini', 'Henry', 'Ibrahim', 'Isabel', 'Jasmine',
    'Javier', 'Jing', 'Julia', 'Kabir', 'Katya', 'Lakshmi', 'Lucas', 'Lucia',
    'Madhav', 'Marcus', 'Mariana', 'Martin', 'Meera', 'Miguel', 'Nour',
    'Oksana', 'Patrick', 'Paulo', 'Rachel', 'Rafael', 'Rashid', 'Ravi',
    'Rebecca', 'Reem', 'Ricardo', 'Rita', 'Sadia', 'Salim', 'Samantha',
    'Sebastian', 'Shireen', 'Simon', 'Sneha', 'Stephanie', 'Suresh', 'Talia',
    'Tomas', 'Usman', 'Valeria', 'Victor', 'Wei', 'Xiao', 'Yasmin', 'Younis',
    'Zara', 'Zoya', 'Adam', 'Bruno', 'Celine', 'Dario',
)

LAST_NAMES = (
    'Al Mansoori', 'Al Shamsi', 'Sharma', 'Patel', 'Whitfield', 'Brennan',
    'Hassan', 'Rahman', 'Lin', 'Zhao', 'Petrov', 'Sokolova', 'Mitchell',
    'Okafor', 'Haddad', 'Nasser', 'Iyer', 'Reddy', 'Clarke', 'Fairbanks',
    'Khan', 'Siddiqui', 'Mendoza', 'Rivera', 'Darwish', 'Jaber', 'Menon',
    'Pillai', 'Harrington', 'Byrne', 'Al Suwaidi', 'Al Blooshi', 'Desai',
    'Chowdhury', 'Sullivan', 'Pereira', 'Saleh', 'Younis', 'Volkov',
    'Kuznetsova', 'Abbott', 'Lowry', 'Rashid', 'Qureshi', 'Verma', 'Nair',
    'Ashworth', 'Delaney', 'Mahmoud', 'Zayed', 'Fernandes', 'Dsouza',
    'Baptiste', 'Moreau', 'Kapoor', 'Joshi', 'Pennington', 'Kavanagh',
    'Othman', 'Barakat',
    'Abdullah', 'Acosta', 'Aguilar', 'Ahmadi', 'Alvarez', 'Anand', 'Ansari',
    'Arnold', 'Bakshi', 'Barros', 'Beckett', 'Bhatt', 'Blackwood', 'Carvalho',
    'Castillo', 'Cavendish', 'Chandran', 'Costa', 'Cunningham', 'Dallas',
    'Deshmukh', 'Dominguez', 'Eldridge', 'Escobar', 'Farooq', 'Ferreira',
    'Gallagher', 'Ganesan', 'Gomes', 'Grigoryan', 'Gupta', 'Hadid',
    'Hargreaves', 'Hashmi', 'Hernandez', 'Hoffmann', 'Ibrahim', 'Ishikawa',
    'Jayaraman', 'Karimi', 'Kaur', 'Kowalski', 'Krishnan', 'Lambert',
    'Larsson', 'Leclerc', 'Mahmood', 'Malhotra', 'Marchetti', 'Marsden',
    'Medeiros', 'Mughal', 'Nakamura', 'Navarro', 'Nguyen', 'Oyelaran',
    'Padilla', 'Pannu', 'Pashchenko', 'Prasad', 'Radcliffe', 'Ramirez',
    'Rastogi', 'Rodrigues', 'Romano', 'Rossi', 'Salvatore', 'Santos',
    'Schneider', 'Sebastian', 'Sheikh', 'Silva', 'Subramanian', 'Thakur',
    'Thornton', 'Varghese', 'Vasquez', 'Wadsworth', 'Yamamoto', 'Zhukov',
)


@contextmanager
def settable_timestamps(*models):
    """Let the seeder choose created_at and updated_at.

    Both are stamped automatically on save, which is right for the live app and
    wrong here — it would hand every one of a million clients the same instant
    and throw away the two years of history this whole phase depends on.
    Restored on the way out, and a management command is its own process, so it
    never reaches a running server.
    """
    saved = []
    for model in models:
        for name, flag in (('created_at', 'auto_now_add'), ('updated_at', 'auto_now')):
            field = model._meta.get_field(name)
            saved.append((field, flag, getattr(field, flag)))
            setattr(field, flag, False)
    try:
        yield
    finally:
        for field, flag, previous in saved:
            setattr(field, flag, previous)


@dataclass(frozen=True)
class AgentPools:
    """Who can be given a lead, and how likely each of them is to get one.

    Two pools rather than one: a lead that arrived last month cannot have been
    given to somebody who left eight months ago.
    """

    every_id: tuple
    every_weight: tuple
    current_id: tuple
    current_weight: tuple


# Staff names, deliberately sharing nothing with the pools the clients are
# drawn from. Built the other way round at first — reusing FIRST_NAMES and
# LAST_NAMES — which made every agent name also a client name, so "who is
# assigned to Priya" could not be read as a question about an agent at all:
# 16,596 clients match that name. Disjoint pools make a staff name mean one
# thing.
AGENT_FIRST_NAMES = (
    'Rami', 'Dina', 'Farah', 'Imran', 'Nadia', 'Salma', 'Zaid', 'Hiba',
    'Karim', 'Yara', 'Basel', 'Lina', 'Tamer', 'Mona', 'Adel', 'Rula',
    'Wael', 'Soraya', 'Nabil', 'Jamila',
)

AGENT_LAST_NAMES = (
    'Hourani', 'Chalhoub', 'Tabet', 'Sarkis', 'Maalouf', 'Khoury', 'Rizk',
    'Sayegh', 'Bitar', 'Zogby', 'Fakhoury', 'Ghanem', 'Halabi', 'Kassab',
    'Mouawad', 'Nahas', 'Srour', 'Tannous', 'Wehbe', 'Zeidan',
)

# Every given name against every surname, shuffled once. The order has to be
# stable across runs and across processes, so it comes from a generator of this
# module's own rather than from the seeded one the client loop uses: drawing
# from that would shift every subsequent draw and quietly produce a different
# million rows than the ones Phase 3 was benchmarked against.
AGENT_NAME_SEED = 20261213

AGENT_NAMES = [
    (first, last) for last in AGENT_LAST_NAMES for first in AGENT_FIRST_NAMES
]
random.Random(AGENT_NAME_SEED).shuffle(AGENT_NAMES)


def agent_name(number):
    """The name agent N carries.

    Walking a pre-shuffled list rather than indexing the two pools directly:
    `AGENT_FIRST_NAMES[n % 20]` with `AGENT_LAST_NAMES[n // 20]` is unique,
    but it gives the first twenty agents the same surname, which reads as
    generated the moment anyone scrolls the list.

    400 pairs against a few hundred agents, so names stay distinct.
    """
    return AGENT_NAMES[(number - 1) % len(AGENT_NAMES)]


def ensure_agents(count):
    """Create the agent pool if it is not already there, and weight it.

    Idempotent, so re-seeding does not pile up a second set of agents. The
    weights are what make the books lopsided — a top producer catches twenty
    times what a junior does, which is both true to life and the reason the
    per-agent queries have anything interesting in them.

    Names are applied to agents that already exist as well as to new ones.
    They used to read "Agent 0042", and a database seeded before that changed
    would otherwise have to be dropped to see a real one.
    """
    group, _ = Group.objects.get_or_create(name=AGENTS_GROUP_NAME)

    sizes = [max(1, round(count * tier.share)) for tier in AGENT_TIERS]
    sizes[-1] = max(1, sizes[-1] + count - sum(sizes))

    planned = []
    number = 0
    for tier, size in zip(AGENT_TIERS, sizes):
        for _ in range(size):
            number += 1
            planned.append((f'agent{number:04d}', tier, *agent_name(number)))

    usernames = [username for username, _, _, _ in planned]
    known = set(
        User.objects.filter(username__in=usernames).values_list('username', flat=True)
    )
    missing = [
        User(
            username=username,
            email=f'{username}@example.com',
            first_name=first,
            last_name=last,
            password='!',
            is_active=tier.active,
        )
        for username, tier, first, last in planned
        if username not in known
    ]
    if missing:
        User.objects.bulk_create(missing)

    by_username = {
        user.username: user
        for user in User.objects.filter(username__in=usernames)
    }
    group.user_set.add(*by_username.values())

    renamed = []
    for username, _, first, last in planned:
        user = by_username[username]
        if (user.first_name, user.last_name) != (first, last):
            user.first_name = first
            user.last_name = last
            renamed.append(user)
    if renamed:
        User.objects.bulk_update(renamed, ['first_name', 'last_name'], batch_size=500)

    every_id, every_weight, current_id, current_weight = [], [], [], []
    for username, tier, _, _ in planned:
        user = by_username[username]
        every_id.append(user.pk)
        every_weight.append(tier.weight)
        if tier.active:
            current_id.append(user.pk)
            current_weight.append(tier.weight)

    return AgentPools(
        tuple(every_id), tuple(every_weight),
        tuple(current_id), tuple(current_weight),
    )


def _uuid(rng):
    """A v4 id drawn from the seeded generator rather than from os.urandom.

    uuid4() ignores the seed, which would leave every re-seed with different
    primary keys — and the benchmark harness wants to hold on to one whale's
    id across runs.
    """
    return uuid.UUID(int=rng.getrandbits(128), version=4)


def _tier_plan(rng, clients):
    """One tier per client, shuffled, so the whales are not all at the end."""
    plan = []
    for tier in CLIENT_TIERS:
        plan.extend([tier] * round(clients * tier.share))
    while len(plan) < clients:
        plan.append(CLIENT_TIERS[0])
    del plan[clients:]
    rng.shuffle(plan)
    return plan


def seed(*, clients, agents, batch_size, random_seed, as_of=None, progress=None):
    """Fill the tables. Returns what was actually written.

    The activity total is emergent, not a target — it falls out of the tier
    shape rather than the shape being bent to hit a round five million.

    Every date is measured back from `as_of`, which defaults to midnight this
    morning rather than this instant: two runs on the same day then produce
    identical rows, and passing an explicit date reproduces an older run
    exactly. Wall-clock "now" would shift all two years of history by however
    long it took to type the second command.
    """
    rng = random.Random(random_seed)
    now = as_of or timezone.now().replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    earliest = now - timedelta(days=HISTORY_DAYS)
    history_seconds = HISTORY_DAYS * 86400
    cluster_seconds = CLUSTER_DAYS * 86400

    pools = ensure_agents(agents)
    tiers = _tier_plan(rng, clients)

    sources = tuple(SOURCE_WEIGHTS)
    source_weights = tuple(SOURCE_WEIGHTS.values())
    types = tuple(ACTIVITY_WEIGHTS)
    type_weights = tuple(ACTIVITY_WEIGHTS.values())

    # The same mix with everything that is not contact removed, used for the
    # one entry every contacted client is guaranteed to have.
    contact_types = tuple(
        kind for kind in ACTIVITY_WEIGHTS if kind in CONTACT_ACTIVITY_TYPES
    )
    contact_weights = tuple(
        weight for kind, weight in ACTIVITY_WEIGHTS.items()
        if kind in CONTACT_ACTIVITY_TYPES
    )

    # 2% of all clients, but drawn only from a 45-day window, so the rate
    # inside that window is what has to be scaled up.
    uncontacted_rate = min(
        1.0, UNCONTACTED_SHARE * HISTORY_DAYS / UNCONTACTED_WINDOW_DAYS
    )
    uncontacted_after = now - timedelta(days=UNCONTACTED_WINDOW_DAYS)
    departed_after = now - timedelta(days=DEPARTED_SILENCE_DAYS)

    written = {'clients': 0, 'activities': 0}
    pending = []

    with settable_timestamps(Client, Activity):
        for start in range(0, clients, batch_size):
            size = min(batch_size, clients - start)

            # Drawn per batch rather than per row: random.choices rebuilds its
            # cumulative weights on every call, which at a million calls is the
            # slowest thing in the script by a distance.
            picked_sources = rng.choices(sources, source_weights, k=size)
            from_everyone = rng.choices(pools.every_id, pools.every_weight, k=size)
            from_current = rng.choices(pools.current_id, pools.current_weight, k=size)

            batch, plans = [], []
            for offset in range(size):
                tier = tiers[start + offset]
                created = earliest + timedelta(seconds=rng.randrange(history_seconds))
                lifetime = (now - created).total_seconds()

                owner_id = (
                    from_current[offset] if created > departed_after
                    else from_everyone[offset]
                )

                uncontacted = (
                    created > uncontacted_after and rng.random() < uncontacted_rate
                )

                if uncontacted:
                    # Nothing has happened to this lead but arriving. Two
                    # entries, both stamped at the moment it landed — exactly
                    # what the live ingest path writes. A lead with a logged
                    # viewing on its timeline is not a lead nobody has spoken
                    # to, and the two used to be drawn independently.
                    times = [created, created]
                else:
                    # At least two: the assignment, then something that is
                    # genuinely contact. "Contacted" with nothing but an
                    # assignment on the record was the other half of the same
                    # contradiction.
                    count = max(
                        2, rng.randint(tier.min_activities, tier.max_activities)
                    )
                    times = [created]
                    for _ in range(count - 1):
                        if tier.ongoing:
                            gap = rng.random() * lifetime
                        else:
                            gap = rng.expovariate(1 / cluster_seconds)
                            if gap > lifetime:
                                # Clamping to the ceiling piled thousands of
                                # activities onto one instant, which is how a
                                # flat timestamp ends up repeated across
                                # unrelated records.
                                gap = rng.random() * lifetime
                        times.append(created + timedelta(seconds=gap))

                follow_up = None
                if not uncontacted and rng.random() < FOLLOW_UP_SHARE:
                    follow_up = now + timedelta(
                        seconds=rng.randrange(FOLLOW_UP_WINDOW_DAYS * 86400)
                    )

                first = rng.choice(FIRST_NAMES)
                last = rng.choice(LAST_NAMES)
                number = start + offset

                client = Client(
                    id=_uuid(rng),
                    name=f'{first} {last}',
                    email=f'{first}.{last}{number}@example.com'.lower().replace(' ', ''),
                    phone=f'+9715{rng.randrange(10 ** 7, 10 ** 8)}',
                    source=picked_sources[offset],
                    uncontacted=uncontacted,
                    follow_up_at=follow_up,
                    last_activity_at=max(times),
                    owner_id=owner_id,
                    created_at=created,
                    updated_at=created,
                )
                batch.append(client)
                plans.append((client.id, owner_id, times, uncontacted))

            Client.objects.bulk_create(batch, batch_size=batch_size)
            written['clients'] += len(batch)

            reached = [plan for plan in plans if not plan[3]]
            # One guaranteed contact each, then the ordinary mix for whatever
            # follows it.
            first_contacts = iter(
                rng.choices(contact_types, contact_weights, k=len(reached))
            )
            follow_on = sum(len(plan[2]) for plan in reached) - 2 * len(reached)
            picked_types = iter(rng.choices(types, type_weights, k=follow_on))

            for client_id, owner_id, times, is_uncontacted in plans:
                for index, happened in enumerate(times):
                    if is_uncontacted:
                        kind = (
                            ActivityType.STATUS_CHANGE if index == 0
                            else ActivityType.ASSIGNMENT
                        )
                        actor = None
                    elif index == 0:
                        kind, actor = ActivityType.ASSIGNMENT, None
                    elif index == 1:
                        kind, actor = next(first_contacts), owner_id
                    else:
                        kind = next(picked_types)
                        actor = None if kind == ActivityType.STATUS_CHANGE else owner_id

                    if kind in SYSTEM_ACTIVITY_TYPES:
                        # The system records itself as it happens. Only a
                        # person writes something up hours later.
                        logged = happened
                    else:
                        # Logged a little after the fact, sometimes a day or
                        # two — the whole reason timelines order by
                        # occurred_at. Drawn inside the room available rather
                        # than clamped to now, which used to stack thousands
                        # of records on a single timestamp.
                        room = max((now - happened).total_seconds(), 0.0)
                        delay = rng.random() * min(LOG_DELAY_SECONDS, room)
                        logged = happened + timedelta(seconds=delay)
                    pending.append(Activity(
                        id=_uuid(rng),
                        client_id=client_id,
                        type=kind,
                        title=ACTIVITY_TITLES[kind],
                        body=rng.choice(BODY_SAMPLES) if kind in BODY_TYPES else '',
                        occurred_at=happened,
                        performed_by_id=actor,
                        created_at=logged,
                        updated_at=logged,
                    ))

                    if len(pending) >= batch_size:
                        Activity.objects.bulk_create(pending, batch_size=batch_size)
                        written['activities'] += len(pending)
                        pending.clear()

            if settings.DEBUG:
                # Django keeps every statement it runs when DEBUG is on, and a
                # thousand multi-megabyte INSERTs is how this runs the container
                # out of memory.
                reset_queries()

            if progress is not None:
                progress(written['clients'], written['activities'])

        if pending:
            Activity.objects.bulk_create(pending, batch_size=batch_size)
            written['activities'] += len(pending)
            pending.clear()

    return written
