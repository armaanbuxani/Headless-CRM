"""The agent directory — who the owner ids in every other response belong to."""

from urllib.parse import quote

from django.contrib.auth.models import Group, User

from crm.constants import AGENTS_GROUP_NAME
from crm.tests.base import ApiTestCase


class AgentListTests(ApiTestCase):
    """What the directory returns, and who it leaves out."""

    def setUp(self):
        self.priya = self.make_agent('agent0001', 'Priya', 'Nair')
        self.omar = self.make_agent('agent0002', 'Omar', 'Haddad')
        self.as_read()

    def test_list_returns_id_and_name_only(self):
        response = self.client.get(self.AGENTS_URL)

        self.assertEqual(response.status_code, 200)
        row = response.json()['results'][0]
        self.assertEqual(set(row), {'id', 'name'})

    def test_email_and_username_are_not_exposed(self):
        body = self.client.get(self.AGENTS_URL).content.decode()

        self.assertNotIn('example.com', body)
        self.assertNotIn('agent0001', body)

    def test_a_user_outside_the_group_is_not_listed(self):
        self.make_agent('outsider', 'Dana', 'Outsider', in_group=False)

        names = [row['name'] for row in self.client.get(self.AGENTS_URL).json()['results']]

        self.assertNotIn('Dana Outsider', names)

    def test_the_admin_account_is_not_listed(self):
        User.objects.create_superuser('root', 'root@example.com', 'irrelevant')

        names = [row['name'] for row in self.client.get(self.AGENTS_URL).json()['results']]

        self.assertNotIn('root', names)
        self.assertEqual(len(names), 2)

    def test_one_agent_by_id(self):
        response = self.client.get(f'{self.AGENTS_URL}/{self.priya.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'id': self.priya.pk, 'name': 'Priya Nair'})

    def test_a_non_agent_is_not_reachable_by_id(self):
        outsider = self.make_agent('outsider', 'Dana', 'Outsider', in_group=False)

        response = self.client.get(f'{self.AGENTS_URL}/{outsider.pk}')

        self.assertEqual(response.status_code, 404)
        self.assertNotIn('Dana', response.content.decode())

    def test_a_nameless_agent_falls_back_to_the_username(self):
        nameless = self.make_agent('agent0003')

        response = self.client.get(f'{self.AGENTS_URL}/{nameless.pk}')

        self.assertEqual(response.json()['name'], 'agent0003')


class AgentsAreReadOnlyTests(ApiTestCase):
    """Agents come from the seed and from admin, never from a CRM key."""

    def setUp(self):
        self.agent = self.make_agent('agent0001', 'Priya', 'Nair')
        self.as_write()

    def test_creating_an_agent_is_refused(self):
        response = self.client.post(
            self.AGENTS_URL,
            {'name': 'Someone New'},
            format='json',
        )

        self.assertEqual(response.status_code, 405)

    def test_changing_or_deleting_an_agent_is_refused(self):
        detail_url = f'{self.AGENTS_URL}/{self.agent.pk}'

        for method in ('put', 'patch', 'delete'):
            with self.subTest(method=method):
                response = getattr(self.client, method)(
                    detail_url,
                    {'name': 'Renamed'},
                    format='json',
                )
                self.assertEqual(response.status_code, 405)

        self.agent.refresh_from_db()
        self.assertEqual(self.agent.first_name, 'Priya')


class AgentSearchTests(ApiTestCase):
    """?name= is how the MCP server turns "Priya" into an owner id."""

    def setUp(self):
        self.make_agent('agent0001', 'Priya', 'Nair')
        self.make_agent('agent0002', 'Priya', 'Qureshi')
        self.make_agent('agent0003', 'Omar', 'Haddad')
        self.as_read()

    def names_for(self, query):
        response = self.client.get(f'{self.AGENTS_URL}?name={query}')
        self.assertEqual(response.status_code, 200)
        return [row['name'] for row in response.json()['results']]

    def test_search_ignores_case(self):
        for query in ('priya', 'PRIYA', 'PrIyA'):
            with self.subTest(query=query):
                self.assertEqual(
                    sorted(self.names_for(query)),
                    ['Priya Nair', 'Priya Qureshi'],
                )

    def test_search_matches_a_surname(self):
        self.assertEqual(self.names_for('nair'), ['Priya Nair'])

    def test_an_ambiguous_name_returns_every_match(self):
        """The MCP server disambiguates by asking; the API just answers."""
        self.assertEqual(len(self.names_for('priya')), 2)

    def test_a_name_matching_nobody_returns_an_empty_list(self):
        response = self.client.get(f'{self.AGENTS_URL}?name=nobodyhere')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['results'], [])

    def test_an_empty_name_returns_everyone(self):
        self.assertEqual(len(self.names_for('')), 3)

    def test_usernames_are_not_searched(self):
        """Every seeded username starts with "agent", so searching them would
        make ?name=agent return the whole agency for no visible reason."""
        self.assertEqual(self.names_for('agent'), [])


class AgentPagingTests(ApiTestCase):
    """A directory is paged like every other list in this API."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.expected = []
        for number in range(1, 26):
            username = f'agent{number:04d}'
            agent = cls().make_agent(username, f'First{number:02d}', f'Last{number:02d}')
            cls.expected.append(agent.get_full_name())

    def setUp(self):
        self.as_read()

    def test_the_first_page_is_ordered_by_username_and_holds_twenty(self):
        results = self.client.get(self.AGENTS_URL).json()['results']

        self.assertEqual(len(results), 20)
        self.assertEqual([row['name'] for row in results], self.expected[:20])

    def test_following_the_cursor_reaches_the_rest_without_repeats(self):
        first = self.client.get(self.AGENTS_URL).json()
        second = self.client.get(first['next']).json()

        first_names = [row['name'] for row in first['results']]
        second_names = [row['name'] for row in second['results']]

        self.assertEqual(second_names, self.expected[20:])
        self.assertEqual(set(first_names) & set(second_names), set())

    def test_paging_all_the_way_through_returns_each_agent_once(self):
        seen = []
        url = self.AGENTS_URL
        while url:
            page = self.client.get(url).json()
            seen.extend(row['name'] for row in page['results'])
            url = page['next']

        self.assertEqual(seen, self.expected)
        self.assertEqual(len(seen), len(set(seen)))

    def test_limit_is_honoured(self):
        self.assertEqual(len(self.client.get(f'{self.AGENTS_URL}?limit=5').json()['results']), 5)

    def test_a_filter_survives_paging(self):
        page = self.client.get(f'{self.AGENTS_URL}?name=First0&limit=5').json()
        self.assertEqual(len(page['results']), 5)

        second = self.client.get(page['next']).json()
        names = [row['name'] for row in second['results']]

        self.assertTrue(names)
        self.assertTrue(all('First0' in name for name in names))


class AgentPageSizeCapTests(ApiTestCase):
    """The ceiling on ?limit, with enough agents present to actually hit it.

    Its own class because proving a cap of 200 needs more than 200 rows, and
    the other paging tests read better at a size you can count.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        group, _ = Group.objects.get_or_create(name=AGENTS_GROUP_NAME)
        agents = User.objects.bulk_create([
            User(username=f'agent{number:04d}', first_name=f'First{number:04d}')
            for number in range(1, 206)
        ])
        group.user_set.add(*agents)

    def test_a_limit_above_the_ceiling_is_capped(self):
        self.as_read()

        results = self.client.get(f'{self.AGENTS_URL}?limit=500').json()['results']

        self.assertEqual(len(results), 200)


class AgentFullNameSearchTests(ApiTestCase):
    """A staff name lives in two columns, and people type it as one string.

    Matching the whole string against either column meant "Farah Wehbe" found
    nobody — it is contained in neither her first name nor her last. That is
    the first thing anyone types, and the failure was silent: an empty list
    reads as "no such agent" rather than "try a shorter string".
    """

    def setUp(self):
        self.make_agent('agent0001', 'Farah', 'Wehbe')
        self.make_agent('agent0002', 'Farah', 'Maalouf')
        self.make_agent('agent0003', 'Rula', 'Wehbe')
        self.as_read()

    def names_for(self, query):
        response = self.client.get(f'{self.AGENTS_URL}?name={quote(query)}')
        self.assertEqual(response.status_code, 200)
        return sorted(row['name'] for row in response.json()['results'])

    def test_a_full_name_finds_that_person(self):
        self.assertEqual(self.names_for('Farah Wehbe'), ['Farah Wehbe'])

    def test_case_does_not_matter(self):
        self.assertEqual(self.names_for('farah wehbe'), ['Farah Wehbe'])

    def test_the_words_may_arrive_in_either_order(self):
        self.assertEqual(self.names_for('Wehbe Farah'), ['Farah Wehbe'])

    def test_part_of_each_word_is_enough(self):
        self.assertEqual(self.names_for('far weh'), ['Farah Wehbe'])

    def test_one_word_still_matches_everybody_who_has_it(self):
        self.assertEqual(
            self.names_for('Farah'), ['Farah Maalouf', 'Farah Wehbe']
        )
        self.assertEqual(
            self.names_for('Wehbe'), ['Farah Wehbe', 'Rula Wehbe']
        )

    def test_a_word_that_matches_nobody_narrows_to_nothing(self):
        """Every word has to land somewhere — otherwise "Farah Nobody" would
        quietly return every Farah."""
        self.assertEqual(self.names_for('Farah Nobody'), [])

    def test_extra_whitespace_is_not_a_search_term(self):
        self.assertEqual(self.names_for('  Farah   Wehbe  '), ['Farah Wehbe'])
