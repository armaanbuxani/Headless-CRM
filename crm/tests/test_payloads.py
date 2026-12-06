import json
from pathlib import Path

from django.test import SimpleTestCase

PAYLOAD_DIR = Path(__file__).resolve().parent / 'payloads'
PAYLOADS = ('bayut', 'facebook', 'website', 'typeform')


class PayloadFixtureTests(SimpleTestCase):
    """Stored exactly as the four sources send them.

    These files are the fixtures for 2.2, 2.3 and 2.6. Tidying one would
    change the meaning of every later test without failing any of them, so
    the shapes are pinned here.
    """

    def load(self, name):
        with open(PAYLOAD_DIR / f'{name}.json') as handle:
            return json.load(handle)

    def test_all_four_parse(self):
        for name in PAYLOADS:
            with self.subTest(payload=name):
                self.assertIsInstance(self.load(name), dict)

    def test_the_documented_values_sit_at_the_documented_paths(self):
        bayut = self.load('bayut')
        self.assertEqual(bayut['enquirer']['fullName'], 'Fatima Al-Rashid')
        self.assertEqual(bayut['enquirer']['mobileNo'], '0501234567')
        self.assertEqual(bayut['propRef'], 'BY-88213')

        website = self.load('website')
        self.assertEqual(website['name'], 'Fatima Al-Rashid')
        self.assertEqual(website['tel'], '+971 50 123 4567')

        # Facebook and Typeform both hide their values inside lists, which is
        # why pointing at a list item by a match rather than a position has
        # to exist at all.
        facebook = {
            field['name']: field['values'][0]
            for field in self.load('facebook')['field_data']
        }
        self.assertEqual(facebook['full_name'], 'Fatima Al-Rashid')
        self.assertEqual(facebook['phone_number'], '00971501234567')

        typeform = {
            answer['field']['ref']: answer
            for answer in self.load('typeform')['form_response']['answers']
        }
        self.assertEqual(typeform['name_q']['text'], 'Fatima Al-Rashid')
        self.assertEqual(typeform['phone_q']['phone_number'], '+971501234567')

    def test_the_same_person_arrives_from_all_four(self):
        self.assertEqual(
            self.load('bayut')['enquirer']['emailAddress'],
            self.load('website')['mail'],
        )

    def test_the_four_phone_formats_are_all_different(self):
        """2.3's entire test case. Asserting it here means the phone cleaner
        cannot be written against accidentally identical inputs."""
        facebook = next(
            field['values'][0]
            for field in self.load('facebook')['field_data']
            if field['name'] == 'phone_number'
        )
        typeform = next(
            answer['phone_number']
            for answer in self.load('typeform')['form_response']['answers']
            if answer['field']['ref'] == 'phone_q'
        )
        phones = [
            self.load('bayut')['enquirer']['mobileNo'],
            facebook,
            self.load('website')['tel'],
            typeform,
        ]

        self.assertEqual(len(set(phones)), 4)
