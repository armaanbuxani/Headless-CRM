from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.db import transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from crm.constants import AGENTS_GROUP_NAME, ActivityType
from crm.models import Activity, Client
from crm.services.assignment import agent_pool, next_agent


class AgentPoolTests(TestCase):
    """Who counts as an agent, and who does not."""

    @classmethod
    def setUpTestData(cls):
        # Referenced through the constant, not the literal "Agents" — a
        # literal here is how one constant quietly becomes two.
        cls.group = Group.objects.create(name=AGENTS_GROUP_NAME)

        cls.priya = User.objects.create_user('priya')
        cls.ahmed = User.objects.create_user('ahmed')
        cls.on_leave = User.objects.create_user('onleave', is_active=False)
        cls.group.user_set.add(cls.priya, cls.ahmed, cls.on_leave)

        cls.accountant = User.objects.create_user('accountant')
        cls.admin = User.objects.create_superuser(
            'admin',
            email='admin@example.com',
            password='not-a-real-password',
        )

    def test_the_pool_is_exactly_the_active_members(self):
        self.assertCountEqual(agent_pool(), [self.priya, self.ahmed])

    def test_a_deactivated_member_is_excluded(self):
        self.assertNotIn(self.on_leave, agent_pool())

    def test_someone_outside_the_group_is_excluded(self):
        self.assertNotIn(self.accountant, agent_pool())

    def test_a_superuser_is_not_automatically_an_agent(self):
        """Guards the plausible shortcut of treating staff as agents."""
        self.assertNotIn(self.admin, agent_pool())


class NoAgentsTests(TestCase):
    """An unassigned lead is a problem. A refused lead is a disaster."""

    def test_no_group_at_all(self):
        """Fails differently from an empty queryset, so it gets its own case."""
        self.assertIsNone(next_agent())

    def test_an_empty_group(self):
        Group.objects.create(name=AGENTS_GROUP_NAME)
        self.assertIsNone(next_agent())

    def test_every_member_deactivated(self):
        group = Group.objects.create(name=AGENTS_GROUP_NAME)
        group.user_set.add(User.objects.create_user('onleave', is_active=False))

        self.assertIsNone(next_agent())


class LongestWaitingTests(TestCase):
    """Round-robin, read from the clients rather than from the timeline."""

    def setUp(self):
        self.group = Group.objects.create(name=AGENTS_GROUP_NAME)
        self.priya = User.objects.create_user('priya')
        self.ahmed = User.objects.create_user('ahmed')
        self.group.user_set.add(self.priya, self.ahmed)

    def give_lead_to(self, agent, created_at=None):
        client = Client.objects.create(name='Fatima Al-Rashid', owner=agent)
        if created_at is not None:
            Client.objects.filter(pk=client.pk).update(created_at=created_at)
        return client

    def test_an_agent_who_has_never_had_a_lead_goes_first(self):
        self.give_lead_to(self.priya)
        self.assertEqual(next_agent(), self.ahmed)

    def test_otherwise_the_oldest_last_lead_goes_next(self):
        now = timezone.now()
        self.give_lead_to(self.priya, created_at=now - timedelta(days=3))
        self.give_lead_to(self.ahmed, created_at=now - timedelta(hours=1))

        self.assertEqual(next_agent(), self.priya)

    def test_two_never_assigned_agents_resolve_deterministically(self):
        """Both sort first, so without a tie-break this test flakes."""
        self.assertEqual(next_agent(), next_agent())
        self.assertEqual(next_agent(), self.priya)

    def test_three_leads_across_three_agents_land_on_three_owners(self):
        """The fairness claim asserted directly rather than implied."""
        omar = User.objects.create_user('omar')
        self.group.user_set.add(omar)

        owners = []
        for _ in range(3):
            agent = next_agent()
            self.give_lead_to(agent)
            owners.append(agent)

        self.assertCountEqual(owners, [self.priya, self.ahmed, omar])

    def test_the_timeline_is_genuinely_ignored(self):
        """The only test that proves the decision rather than its side
        effects. It fails the moment someone "improves" the query to read
        from ASSIGNMENT activities.
        """
        now = timezone.now()
        priyas = self.give_lead_to(self.priya, created_at=now - timedelta(days=3))
        self.give_lead_to(self.ahmed, created_at=now - timedelta(hours=1))

        # An assignment entry that says the opposite of what the clients say.
        Activity.objects.create(
            client=priyas,
            type=ActivityType.ASSIGNMENT,
            performed_by=self.priya,
            occurred_at=now,
        )

        self.assertEqual(next_agent(), self.priya)

    def test_a_manual_reassignment_moves_the_order(self):
        """A consequence of reading from clients rather than an append-only
        log. Pinned as intended rather than discovered."""
        now = timezone.now()
        self.give_lead_to(self.priya, created_at=now - timedelta(days=3))
        recent = self.give_lead_to(self.ahmed, created_at=now - timedelta(hours=1))
        self.assertEqual(next_agent(), self.priya)

        # Hand Ahmed's recent lead to Priya. He now has none at all, so he
        # goes to the front and she goes to the back.
        recent.owner = self.priya
        recent.save()

        self.assertEqual(next_agent(), self.ahmed)

    def test_an_unassigned_client_disturbs_nothing(self):
        """Decision 4 guarantees these exist."""
        Client.objects.create(name='Nobody owns me', owner=None)
        self.give_lead_to(self.priya)

        self.assertEqual(next_agent(), self.ahmed)

    def test_deactivating_an_agent_leaves_the_rest_in_order(self):
        now = timezone.now()
        omar = User.objects.create_user('omar')
        self.group.user_set.add(omar)

        self.give_lead_to(self.priya, created_at=now - timedelta(days=3))
        self.give_lead_to(self.ahmed, created_at=now - timedelta(days=2))
        self.give_lead_to(omar, created_at=now - timedelta(days=1))
        self.assertEqual(next_agent(), self.priya)

        self.priya.is_active = False
        self.priya.save()

        self.assertEqual(next_agent(), self.ahmed)


class LockingTests(TransactionTestCase):
    """Proving two simultaneous requests cannot pick the same agent needs real
    concurrent connections — slow, and flaky when it matters least. What is
    pinned here is that running unlocked is refused rather than allowed to
    happen quietly.

    TransactionTestCase rather than TestCase because TestCase wraps every test
    in a transaction, which is the exact condition being tested for.
    """

    def setUp(self):
        group = Group.objects.create(name=AGENTS_GROUP_NAME)
        group.user_set.add(User.objects.create_user('priya'))

    def test_picking_an_agent_outside_a_transaction_is_refused(self):
        with self.assertRaises(transaction.TransactionManagementError):
            next_agent()

    def test_inside_a_transaction_it_picks(self):
        with transaction.atomic():
            self.assertIsNotNone(next_agent())
