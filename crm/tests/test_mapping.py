import json
from pathlib import Path

from django.test import SimpleTestCase

from crm.services.mapping import (
    MISSING,
    MappingError,
    PathSyntaxError,
    apply_mapping,
    as_text,
    check_mapping,
    parse_path,
    resolve,
)

PAYLOAD_DIR = Path(__file__).resolve().parent / 'payloads'

# The mapping each source would really be given. 2.3 and 2.4 read the same
# four, so the shapes are pinned here before anything consumes them.
MAPPINGS = {
    'bayut': {
        'name': 'enquirer.fullName',
        'email': 'enquirer.emailAddress',
        'phone': 'enquirer.mobileNo',
        'custom:Property Reference': 'propRef',
    },
    'facebook': {
        'name': 'field_data[name=full_name].values[0]',
        'email': 'field_data[name=email].values[0]',
        'phone': 'field_data[name=phone_number].values[0]',
        'custom:Area': 'field_data[name=which_area].values[0]',
    },
    'website': {
        'name': 'name',
        'email': 'mail',
        'phone': 'tel',
        'notes': 'msg',
    },
    'typeform': {
        'name': 'form_response.answers[field.ref=name_q].text',
        'email': 'form_response.answers[field.ref=email_q].email',
        'phone': 'form_response.answers[field.ref=phone_q].phone_number',
        'custom:Budget': 'form_response.answers[field.ref=budget_q].number',
    },
}


def load_payload(name):
    with open(PAYLOAD_DIR / f'{name}.json') as handle:
        return json.load(handle)


class ResolveAnswerTests(SimpleTestCase):
    """A path has three possible answers, not two."""

    def test_absent_and_null_are_different_answers(self):
        """2.6 keeps a path that lands on an empty field and discards one
        that lands on nothing. Collapsing both to None makes it unbuildable.
        """
        self.assertIsNone(resolve({'mobileNo': None}, 'mobileNo'))
        self.assertIs(resolve({}, 'mobileNo'), MISSING)

    def test_falsy_values_resolve_to_themselves(self):
        """A resolver written with `if not value` passes the null test and
        fails every one of these."""
        for value in ('', 0, False, [], {}):
            with self.subTest(value=repr(value)):
                self.assertEqual(resolve({'a': value}, 'a'), value)
                self.assertIsNot(resolve({'a': value}, 'a'), MISSING)

    def test_the_marker_is_nothing_else(self):
        for other in (None, '', 0, False, [], {}):
            with self.subTest(other=repr(other)):
                self.assertNotEqual(MISSING, other)


class ResolveMatchTests(SimpleTestCase):
    """Finding a list item by what is in it, rather than by position."""

    def test_facebook_is_found_by_name(self):
        payload = load_payload('facebook')
        self.assertEqual(
            resolve(payload, 'field_data[name=full_name].values[0]'),
            'Fatima Al-Rashid',
        )

    def test_typeform_is_found_by_a_nested_key(self):
        payload = load_payload('typeform')
        self.assertEqual(
            resolve(payload, 'form_response.answers[field.ref=name_q].text'),
            'Fatima Al-Rashid',
        )

    def test_the_answer_does_not_depend_on_position(self):
        """The test this whole feature exists for. A positional resolver
        passes every other test in this class and fails this one."""
        payload = load_payload('facebook')
        path = 'field_data[name=phone_number].values[0]'
        before = resolve(payload, path)

        fields = payload['field_data']
        payload['field_data'] = [fields[2]] + fields[:2] + fields[3:]

        self.assertEqual(resolve(payload, path), before)
        self.assertEqual(before, '00971501234567')

    def test_no_match_is_a_miss_not_a_crash(self):
        payload = load_payload('facebook')
        self.assertIs(
            resolve(payload, 'field_data[name=nope].values[0]'),
            MISSING,
        )

    def test_matching_into_an_object_is_a_miss(self):
        payload = load_payload('bayut')
        self.assertIs(resolve(payload, 'enquirer[fullName=x]'), MISSING)

    def test_whitespace_in_a_match_value_is_significant(self):
        """Equality only, no quoting, nothing trimmed — so the space is part
        of the value. Pinned so nobody helpfully strips it later."""
        payload = load_payload('facebook')
        self.assertIs(
            resolve(payload, 'field_data[name= full_name].values[0]'),
            MISSING,
        )

    def test_a_number_matches_its_text_form(self):
        payload = {'rows': [{'id': 5, 'who': 'Fatima'}]}
        self.assertEqual(resolve(payload, 'rows[id=5].who'), 'Fatima')

    def test_adjacent_brackets(self):
        self.assertEqual(resolve({'a': [[1, 2], [3, 4]]}, 'a[0][1]'), 2)


class ParsePathTests(SimpleTestCase):
    """A path that cannot be read is refused when an adapter is saved."""

    def test_an_unclosed_bracket_is_refused(self):
        with self.assertRaises(PathSyntaxError):
            parse_path('field_data[name=full_name')

    def test_a_non_numeric_position_is_refused(self):
        with self.assertRaises(PathSyntaxError):
            parse_path('values[abc]')

    def test_an_empty_match_value_is_refused(self):
        """Almost certainly a typo. Refusing it at save time beats silently
        matching entries whose key happens to be blank."""
        with self.assertRaises(PathSyntaxError):
            parse_path('field_data[name=]')

    def test_an_empty_path_is_refused(self):
        with self.assertRaises(PathSyntaxError):
            parse_path('')


class AcceptedGapTests(SimpleTestCase):
    """Known limits, pinned here so they are decisions rather than surprises."""

    def test_a_key_containing_a_dot_is_unaddressable(self):
        self.assertIs(resolve({'a.b': 1}, 'a.b'), MISSING)

    def test_a_match_value_containing_a_closing_bracket_cannot_be_written(self):
        payload = {'rows': [{'k': 'x]y', 'who': 'Fatima'}]}
        self.assertIs(resolve(payload, 'rows[k=x]y].who'), MISSING)


class CoercionTests(SimpleTestCase):
    def test_a_number_is_text_in_a_field_and_a_number_in_a_custom_field(self):
        """The split is only real if both halves hold, so both run here."""
        payload = load_payload('typeform')
        path = 'form_response.answers[field.ref=budget_q].number'

        result = apply_mapping(payload, {'notes': path, 'custom:Budget': path})

        self.assertEqual(result.fields['notes'], '2500000')
        self.assertEqual(result.custom_fields['Budget'], 2500000)

    def test_booleans_and_floats_are_pinned(self):
        self.assertEqual(as_text(True), 'true')
        self.assertEqual(as_text(False), 'false')
        self.assertEqual(as_text(2.5), '2.5')

    def test_an_object_or_a_list_never_lands_in_a_field(self):
        bayut = apply_mapping(load_payload('bayut'), {'name': 'enquirer'})
        self.assertEqual(bayut.fields, {})
        self.assertEqual(bayut.unresolved, ['name'])

        facebook = apply_mapping(load_payload('facebook'), {'name': 'field_data'})
        self.assertEqual(facebook.fields, {})
        self.assertEqual(facebook.unresolved, ['name'])

    def test_a_custom_field_keeps_whatever_shape_it_had(self):
        result = apply_mapping(
            load_payload('facebook'),
            {'custom:Areas': 'field_data[name=which_area].values'},
        )
        self.assertEqual(result.custom_fields['Areas'], ['Dubai Marina'])


class ApplyMappingTests(SimpleTestCase):
    def test_a_partial_mapping_splits_into_the_right_buckets(self):
        result = apply_mapping(
            load_payload('bayut'),
            {'name': 'enquirer.fullName', 'phone': 'enquirer.nothingHere'},
        )

        self.assertEqual(result.fields, {'name': 'Fatima Al-Rashid'})
        self.assertEqual(result.unresolved, ['phone'])

    def test_the_buckets_never_overlap(self):
        """What makes "half-broken is visible" true rather than aspirational."""
        result = apply_mapping(
            load_payload('bayut'),
            {
                'name': 'enquirer.fullName',
                'phone': 'enquirer.nothingHere',
                'custom:Property Reference': 'propRef',
                'custom:Missing': 'nothingHere',
            },
        )

        landed = set(result.fields) | {
            f'custom:{key}' for key in result.custom_fields
        }
        self.assertFalse(landed & set(result.unresolved))

    def test_everything_resolving_leaves_an_empty_list_not_none(self):
        result = apply_mapping(load_payload('bayut'), MAPPINGS['bayut'])
        self.assertEqual(result.unresolved, [])

    def test_nothing_resolving_is_distinguishable_from_success(self):
        """2.4 turns this into FAILED, so it cannot look like a quiet success."""
        result = apply_mapping(
            {},
            {'name': 'enquirer.fullName', 'phone': 'enquirer.mobileNo'},
        )

        self.assertEqual(result.fields, {})
        self.assertEqual(result.custom_fields, {})
        self.assertEqual(sorted(result.unresolved), ['name', 'phone'])

    def test_an_empty_mapping_is_three_empty_buckets(self):
        result = apply_mapping(load_payload('bayut'), {})

        self.assertEqual(result.fields, {})
        self.assertEqual(result.custom_fields, {})
        self.assertEqual(result.unresolved, [])

    def test_an_unknown_destination_is_reported_not_passed_on(self):
        """Saving an adapter refuses these, so this only fires for a row that
        predates the check — it must not reach 2.4 as a Client field."""
        result = apply_mapping(load_payload('website'), {'nmae': 'name'})

        self.assertEqual(result.fields, {})
        self.assertEqual(result.unresolved, ['nmae'])


class DestinationRuleTests(SimpleTestCase):
    """Which fields a stranger's payload may write to."""

    def test_the_four_canonical_fields_are_accepted(self):
        for field in ('name', 'email', 'phone', 'notes'):
            with self.subTest(field=field):
                check_mapping({field: 'a.b'})

    def test_system_owned_fields_are_refused(self):
        """Without this a stranger's payload can assign itself to an agent or
        mark itself already contacted."""
        for field in ('owner', 'uncontacted', 'source'):
            with self.subTest(field=field):
                with self.assertRaises(MappingError):
                    check_mapping({field: 'a.b'})

    def test_internal_columns_are_refused(self):
        for field in ('id', 'created_at', 'updated_at'):
            with self.subTest(field=field):
                with self.assertRaises(MappingError):
                    check_mapping({field: 'a.b'})

    def test_a_typo_is_refused(self):
        with self.assertRaises(MappingError):
            check_mapping({'phoen': 'enquirer.mobileNo'})

    def test_custom_names_may_contain_spaces_and_non_ascii(self):
        check_mapping({'custom:Property Reference': 'propRef'})
        check_mapping({'custom:Mètrage': 'propRef'})

    def test_a_custom_destination_needs_a_name(self):
        with self.assertRaises(MappingError):
            check_mapping({'custom:': 'propRef'})

    def test_a_bad_path_is_refused_at_save_time(self):
        with self.assertRaises(MappingError):
            check_mapping({'name': 'field_data[name=full_name'})


class CrossPayloadTests(SimpleTestCase):
    """2.3's input, asserted before 2.3 exists."""

    def test_all_four_sources_become_the_same_person(self):
        for source, mapping in MAPPINGS.items():
            with self.subTest(source=source):
                result = apply_mapping(load_payload(source), mapping)

                self.assertEqual(result.unresolved, [])
                self.assertEqual(result.fields['name'], 'Fatima Al-Rashid')
                self.assertEqual(result.fields['email'], 'fatima.r@example.ae')
                self.assertIn('phone', result.fields)

    def test_the_four_phones_arrive_in_four_different_formats(self):
        phones = {
            source: apply_mapping(load_payload(source), mapping).fields['phone']
            for source, mapping in MAPPINGS.items()
        }

        self.assertEqual(len(set(phones.values())), 4)
        self.assertEqual(phones['bayut'], '0501234567')
        self.assertEqual(phones['facebook'], '00971501234567')
        self.assertEqual(phones['website'], '+971 50 123 4567')
        self.assertEqual(phones['typeform'], '+971501234567')
