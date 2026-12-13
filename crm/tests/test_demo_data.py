"""ensure_agents — the seeded agent pool, and the names it puts on it."""

import random

from django.contrib.auth.models import Group, User
from django.db.models import Count, F, Q
from django.test import TestCase

from crm.constants import (
    AGENTS_GROUP_NAME,
    CONTACT_ACTIVITY_TYPES,
    SYSTEM_ACTIVITY_TYPES,
    ActivityType,
)
from crm.models import Activity, Client
from crm.services.demo_data import (
    AGENT_FIRST_NAMES,
    AGENT_LAST_NAMES,
    AGENT_NAME_SEED,
    AGENT_NAMES,
    FIRST_NAMES,
    LAST_NAMES,
    agent_name,
    ensure_agents,
    seed,
)

POOL = 30


class AgentNamingTests(TestCase):
    """Nobody is called "Agent 0042"."""

    def agents(self):
        return User.objects.filter(groups__name=AGENTS_GROUP_NAME).order_by('username')

    def test_a_fresh_run_gives_agents_real_names(self):
        ensure_agents(POOL)

        for agent in self.agents():
            with self.subTest(username=agent.username):
                self.assertNotIn('Agent ', agent.get_full_name())
                self.assertIn(agent.first_name, AGENT_FIRST_NAMES)
                self.assertIn(agent.last_name, AGENT_LAST_NAMES)

    def test_agents_named_the_old_way_are_renamed_in_place(self):
        """A database seeded before the naming change keeps its ids. Renaming
        only on create would mean dropping it to see a real name."""
        ensure_agents(POOL)
        before = {a.username: a.pk for a in self.agents()}
        self.agents().update(first_name='Agent 0001', last_name='')

        ensure_agents(POOL)

        after = {a.username: a.pk for a in self.agents()}
        self.assertEqual(before, after)
        self.assertFalse(self.agents().filter(first_name='Agent 0001').exists())

    def test_running_twice_produces_the_same_names(self):
        ensure_agents(POOL)
        first = {a.username: a.get_full_name() for a in self.agents()}

        ensure_agents(POOL)
        second = {a.username: a.get_full_name() for a in self.agents()}

        self.assertEqual(first, second)

    def test_a_user_outside_the_planned_set_is_left_alone(self):
        bystander = User.objects.create(
            username='finance01', first_name='Not', last_name='An Agent'
        )

        ensure_agents(POOL)

        bystander.refresh_from_db()
        self.assertEqual(bystander.get_full_name(), 'Not An Agent')

    def test_renaming_leaves_the_rest_of_the_user_alone(self):
        """The rename is a bulk_update scoped to two fields. Nothing else
        about the account is its business."""
        ensure_agents(POOL)
        emails = {a.username: a.email for a in self.agents()}
        active = {a.username: a.is_active for a in self.agents()}
        self.agents().update(first_name='Agent 0001')

        ensure_agents(POOL)

        self.assertEqual({a.username: a.email for a in self.agents()}, emails)
        self.assertEqual({a.username: a.is_active for a in self.agents()}, active)

    def test_an_inactive_agent_stays_inactive_through_a_rename(self):
        ensure_agents(POOL)
        departed = self.agents().filter(is_active=False)
        self.assertTrue(departed.exists(), 'the pool should include departed agents')
        usernames = set(departed.values_list('username', flat=True))

        self.agents().update(first_name='Agent 0001')
        ensure_agents(POOL)

        still_inactive = set(
            self.agents().filter(is_active=False).values_list('username', flat=True)
        )
        self.assertEqual(still_inactive, usernames)

    def test_re_running_creates_no_duplicates(self):
        ensure_agents(POOL)
        count = self.agents().count()

        ensure_agents(POOL)

        self.assertEqual(self.agents().count(), count)
        group = Group.objects.get(name=AGENTS_GROUP_NAME)
        self.assertEqual(group.user_set.count(), count)


class AgentNameShapeTests(TestCase):
    """The properties the shuffled pool exists to give."""

    def test_the_first_sixty_do_not_all_share_a_surname(self):
        """Indexing the pools directly — FIRST[n % 60] with LAST[n // 60] —
        is unique but hands the first sixty agents the same surname, which
        reads as generated the moment anyone scrolls the list."""
        surnames = {agent_name(number)[1] for number in range(1, 61)}

        self.assertGreater(len(surnames), 1)

    def test_names_are_distinct_across_a_realistic_pool(self):
        names = [agent_name(number) for number in range(1, 251)]

        self.assertEqual(len(set(names)), 250)

    def test_the_same_number_always_gives_the_same_name(self):
        self.assertEqual(agent_name(42), agent_name(42))


class SeededRandomnessTests(TestCase):
    """Naming must not consume from the generator the client loop shares.

    Two draws per agent taken from that generator would shift every
    subsequent draw, and the seeded million would stop matching the one
    Phase 3 was benchmarked against.
    """

    def test_the_name_pool_is_built_from_its_own_seed(self):
        """Recomputed independently: the order has to come from
        AGENT_NAME_SEED and nothing else, so two separate processes seeding
        two separate databases agree on who agent0042 is.
        """
        expected = [
            (first, last)
            for last in AGENT_LAST_NAMES
            for first in AGENT_FIRST_NAMES
        ]
        random.Random(AGENT_NAME_SEED).shuffle(expected)

        self.assertEqual(AGENT_NAMES, expected)
        self.assertEqual(agent_name(42), expected[41])

    def test_naming_does_not_touch_the_global_random_state(self):
        """The seed command drives the client loop from the `random` module's
        own state in places. Shuffling at import must not move it."""
        random.seed(20261207)
        expected = [random.random() for _ in range(5)]

        random.seed(20261207)
        ensure_agents(POOL)
        actual = [random.random() for _ in range(5)]

        self.assertEqual(actual, expected)

    def test_agent_name_takes_no_generator_at_all(self):
        """The strongest form of the guarantee: it cannot consume from a
        generator it was never handed."""
        import inspect

        self.assertEqual(
            list(inspect.signature(agent_name).parameters),
            ['number'],
        )


class AgentNamesAreTheirOwnTests(TestCase):
    """Staff names share nothing with client names.

    Built the other way round at first, reusing the client pools, which made
    every agent name also a client name — so "who is assigned to Priya" could
    not be read as a question about an agent at all. The platform fix is
    disjoint pools; the million client records are left alone.
    """

    def test_the_pools_do_not_overlap(self):
        self.assertEqual(set(AGENT_FIRST_NAMES) & set(FIRST_NAMES), set())
        self.assertEqual(set(AGENT_LAST_NAMES) & set(LAST_NAMES), set())

    def test_no_seeded_agent_is_named_like_a_client(self):
        ensure_agents(POOL)

        client_names = set(FIRST_NAMES) | set(LAST_NAMES)
        for agent in User.objects.filter(groups__name=AGENTS_GROUP_NAME):
            with self.subTest(username=agent.username):
                self.assertNotIn(agent.first_name, client_names)
                self.assertNotIn(agent.last_name, client_names)

    def test_the_pool_is_large_enough_for_a_realistic_agency(self):
        """400 combinations against a few hundred agents, so names stay
        distinct without the generator having to try."""
        self.assertGreaterEqual(
            len(AGENT_FIRST_NAMES) * len(AGENT_LAST_NAMES), 250
        )


class SeededDataIsSelfConsistentTests(TestCase):
    """The flag and the timeline have to tell the same story.

    They used to be drawn independently: 58% of uncontacted leads carried a
    logged call, meeting or message, and 42% of contacted clients had nothing
    on record but their assignment. An agent reading one record spotted it
    immediately — a lead nobody had spoken to, with a viewing on the timeline.
    """

    @classmethod
    def setUpTestData(cls):
        seed(clients=400, agents=12, batch_size=100, random_seed=20261207)

    def test_an_uncontacted_lead_has_never_been_contacted(self):
        offenders = (
            Client.objects.filter(uncontacted=True)
            .annotate(contacts=Count(
                'activities',
                filter=Q(activities__type__in=CONTACT_ACTIVITY_TYPES),
            ))
            .filter(contacts__gt=0)
        )

        self.assertEqual(offenders.count(), 0)

    def test_a_contacted_client_has_actually_been_contacted(self):
        offenders = (
            Client.objects.filter(uncontacted=False)
            .annotate(contacts=Count(
                'activities',
                filter=Q(activities__type__in=CONTACT_ACTIVITY_TYPES),
            ))
            .filter(contacts=0)
        )

        self.assertEqual(offenders.count(), 0)

    def test_an_uncontacted_lead_still_has_a_timeline(self):
        """Arriving is something that happened. The live ingest path writes a
        status change and an assignment, and the seed matches it."""
        lead = Client.objects.filter(uncontacted=True).first()
        self.assertIsNotNone(lead, 'the seed should produce some uncontacted leads')

        kinds = set(lead.activities.values_list('type', flat=True))

        self.assertEqual(kinds, {ActivityType.STATUS_CHANGE, ActivityType.ASSIGNMENT})

    def test_the_system_stamps_its_own_entries_as_they_happen(self):
        """A person writes up a call hours later. Nothing writes up an
        assignment hours later — it was recorded by the thing that did it."""
        late = (
            Activity.objects
            .filter(type__in=SYSTEM_ACTIVITY_TYPES)
            .exclude(created_at=F('occurred_at'))
        )

        self.assertEqual(late.count(), 0)

    def test_a_person_s_entry_may_be_written_up_later(self):
        written_up_late = (
            Activity.objects
            .exclude(type__in=SYSTEM_ACTIVITY_TYPES)
            .filter(created_at__gt=F('occurred_at'))
        )

        self.assertGreater(written_up_late.count(), 0)

    def test_nothing_is_recorded_before_it_happened(self):
        impossible = Activity.objects.filter(created_at__lt=F('occurred_at'))

        self.assertEqual(impossible.count(), 0)

    def test_activities_are_not_stacked_on_one_instant(self):
        """Clamping an overshooting gap to the ceiling used to pile thousands
        of unrelated records onto a single timestamp, which reads as generated
        the moment two of them appear side by side."""
        busiest = (
            Activity.objects.values('occurred_at')
            .annotate(n=Count('id'))
            .order_by('-n')
            .first()
        )

        self.assertLess(busiest['n'], Activity.objects.count() * 0.02)

    def test_the_uncontacted_share_stays_small(self):
        """Phase 3's partial index earns its place on this being rare. If the
        seed ever made it common the index would stop being selective and the
        benchmark would stop describing reality."""
        total = Client.objects.count()
        uncontacted = Client.objects.filter(uncontacted=True).count()

        self.assertLess(uncontacted / total, 0.10)
