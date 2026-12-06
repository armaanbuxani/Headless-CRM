import json
from pathlib import Path

from django.test import SimpleTestCase

from crm.services.mapping import apply_mapping
from crm.services.phones import normalise_phone
from crm.tests.test_mapping import MAPPINGS, load_payload

CANONICAL = '+971501234567'


class KeepsWhatItCannotRead(SimpleTestCase):
    """A number we cannot normalise is never thrown away.

    An agent can squint at 0501234 and work it out. Nobody can do anything
    with a blank field, and a lost phone number is a lost customer.
    """

    def test_junk_survives_and_is_reported(self):
        result = normalise_phone('call me')

        self.assertEqual(result.value, 'call me')
        self.assertFalse(result.normalised)

    def test_phone_shaped_but_not_real_also_survives(self):
        """The case that actually happens — a typo rather than prose."""
        result = normalise_phone('0511234567')

        self.assertEqual(result.value, '0511234567')
        self.assertFalse(result.normalised)

    def test_nothing_non_empty_is_ever_dropped(self):
        """Asserted as a property rather than inferred from examples."""
        for raw in ('call me', '0511234567', '050123', '+9715012345678901',
                    '+9715O1234567', 'ask reception'):
            with self.subTest(raw=raw):
                self.assertTrue(normalise_phone(raw).value)

    def test_success_and_failure_are_told_apart(self):
        """A bare string cannot distinguish the two: +971501234567 looks the
        same whether it was produced or handed back. 2.4 needs to know."""
        self.assertTrue(normalise_phone('0501234567').normalised)
        self.assertFalse(normalise_phone('0511234567').normalised)

    def test_an_absent_number_is_not_a_failure(self):
        """2.2 reports an unresolved phone and nothing reaches here. 2.4 must
        only note a failure when `value and not normalised` — otherwise every
        lead without a phone looks like a junk-producing source.
        """
        self.assertEqual(normalise_phone('').value, '')
        self.assertEqual(normalise_phone(None).value, '')


class StrictValidity(SimpleTestCase):
    """Phone-shaped is not good enough — it has to be a real number."""

    def test_the_four_payload_formats_converge(self):
        """Read from the stored files, not retyped. Facebook's 00 prefix is
        the one worth watching."""
        phones = {
            source: apply_mapping(load_payload(source), mapping).fields['phone']
            for source, mapping in MAPPINGS.items()
        }

        for source, raw in phones.items():
            with self.subTest(source=source, raw=raw):
                self.assertEqual(normalise_phone(raw).value, CANONICAL)

    def test_an_already_canonical_number_still_reports_success(self):
        result = normalise_phone(CANONICAL)

        self.assertEqual(result.value, CANONICAL)
        self.assertTrue(result.normalised)

    def test_an_unallocated_prefix_is_refused(self):
        """A regex that counts digits passes every other test in this class
        and fails this one.

        If Etisalat ever allocates 051, this starts failing for a reason that
        is not a bug.
        """
        self.assertFalse(normalise_phone('0511234567').normalised)

    def test_too_short_and_too_long_are_refused(self):
        self.assertFalse(normalise_phone('050123').normalised)
        self.assertFalse(normalise_phone('+9715012345678901').normalised)

    def test_a_letter_among_the_digits_is_refused(self):
        self.assertFalse(normalise_phone('+9715O1234567').normalised)

    def test_punctuation_and_spacing_are_tolerated(self):
        for raw in ('(050) 123-4567', '050.123-4567', ' 050 123 4567 '):
            with self.subTest(raw=raw):
                self.assertEqual(normalise_phone(raw).value, CANONICAL)


class RegionTests(SimpleTestCase):
    def test_the_region_is_actually_consulted(self):
        """Without this a hardcoded 'AE' passes the entire rest of the suite."""
        self.assertEqual(
            normalise_phone('07911123456', 'GB').value,
            '+447911123456',
        )
        self.assertFalse(normalise_phone('07911123456', 'AE').normalised)

    def test_an_explicit_country_code_beats_the_region(self):
        """A Dubai agency gets London buyers. The region only applies to a
        number that arrived without a country code of its own."""
        result = normalise_phone('+442071234567', 'AE')

        self.assertEqual(result.value, '+442071234567')
        self.assertTrue(result.normalised)
