from crm.models import SourceAdapter
from crm.tests.base import ApiTestCase


class AdapterMappingDefaultTests(ApiTestCase):
    """An adapter is created first and filled in afterwards, so an empty
    mapping has to be a real empty mapping."""

    def test_mapping_defaults_to_an_empty_dict(self):
        adapter = SourceAdapter.objects.create(slug='probe', name='Probe')
        # Asserted as == {} rather than falsy on purpose: empty dict and None
        # behave identically in an `if` and completely differently in a `for`,
        # and 2.2 iterates this.
        self.assertEqual(adapter.mapping, {})

        adapter.refresh_from_db()
        self.assertEqual(adapter.mapping, {})

    def test_api_returns_an_empty_mapping_rather_than_omitting_it(self):
        self.as_write()
        response = self.client.post(
            self.ADAPTERS_URL,
            {'slug': 'probe', 'name': 'Probe'},
            format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertIn('mapping', response.json())
        self.assertEqual(response.json()['mapping'], {})


class AdapterMappingValidationTests(ApiTestCase):
    """The mapping is a lookup of destination -> path into the payload.

    One destination having two source paths is unrepresentable in this form,
    which is the whole reason it was chosen — there is no test for it because
    there is no way to express it.
    """

    def setUp(self):
        self.as_write()

    def post_mapping(self, mapping):
        return self.client.post(
            self.ADAPTERS_URL,
            {'slug': 'probe', 'name': 'Probe', 'mapping': mapping},
            format='json',
        )

    def test_the_old_list_form_is_rejected(self):
        """`{"from": ..., "to": ...}` was the shape in the phases doc. Two
        formats quietly coexisting is worse than either one."""
        response = self.post_mapping([{'from': 'enquirer.fullName', 'to': 'name'}])
        self.assertEqual(response.status_code, 400)
        self.assertIn('mapping', response.json())

    def test_null_is_rejected(self):
        response = self.post_mapping(None)
        self.assertEqual(response.status_code, 400)

    def test_a_non_string_path_is_rejected(self):
        response = self.post_mapping({'name': 5})
        self.assertEqual(response.status_code, 400)

    def test_an_empty_path_is_rejected(self):
        response = self.post_mapping({'name': ''})
        self.assertEqual(response.status_code, 400)

    def test_two_destinations_may_share_one_source_path(self):
        """The lookup form forbids one destination having two sources and
        permits one source feeding two destinations. The validator must not
        quietly close that second door."""
        response = self.post_mapping({
            'name': 'enquirer.fullName',
            'custom:Enquirer': 'enquirer.fullName',
        })
        self.assertEqual(response.status_code, 201)


class AdapterSlugTests(ApiTestCase):
    """The slug is the address a third party posts to, so it has to be
    predictable and it has to be unique."""

    def setUp(self):
        self.as_write()

    def create(self, slug, name='Bayut'):
        return self.client.post(
            self.ADAPTERS_URL,
            {'slug': slug, 'name': name},
            format='json',
        )

    def test_a_slug_is_stored_lowercase(self):
        response = self.create('Bayut')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['slug'], 'bayut')
        self.assertTrue(SourceAdapter.objects.filter(slug='bayut').exists())

    def test_slugs_are_unique(self):
        self.assertEqual(self.create('bayut').status_code, 201)

        response = self.create('bayut', name='Bayut again')
        self.assertEqual(response.status_code, 400)
        self.assertIn('slug', response.json())

    def test_a_differently_cased_duplicate_is_refused_not_crashed(self):
        """Lowercasing on save and checking uniqueness case-sensitively would
        pass validation and then blow up at the database."""
        self.assertEqual(self.create('bayut').status_code, 201)

        response = self.create('Bayut', name='Bayut again')
        self.assertEqual(response.status_code, 400)


class AdapterScopeTests(ApiTestCase):
    def test_a_read_only_key_cannot_create_an_adapter(self):
        """Not a re-test of the permission class — it catches a new viewset
        opting out of the global default."""
        self.as_read()
        response = self.client.post(
            self.ADAPTERS_URL,
            {'slug': 'nope', 'name': 'Nope'},
            format='json',
        )
        self.assertEqual(response.status_code, 403)
