"""One phone number, one shape.

`0501234567`, `00971501234567` and `+971 50 123 4567` are the same person.
Everything downstream that wants to recognise a returning customer depends on
them agreeing, so the number is normalised once, on the way in.
"""

from typing import NamedTuple

import phonenumbers

from crm.constants import DEFAULT_PHONE_REGION


class NormalisedPhone(NamedTuple):
    """What came out, and whether it can be trusted.

    `value` is only empty when the input was. A number that cannot be read
    keeps its original text rather than disappearing — an agent can squint at
    `0501234` and work it out, but not at a blank field, and a lost phone
    number is a lost customer.
    """

    value: str
    normalised: bool


def normalise_phone(raw, region=DEFAULT_PHONE_REGION):
    """Produce E.164, or hand back what arrived.

    The check is strict: the number has to be a real one for that country,
    not merely phone-shaped. That is what makes the result trustworthy enough
    to match on, and the fallback above covers the occasional real number a
    carrier has only just started issuing.
    """
    if not isinstance(raw, str) or not raw.strip():
        return NormalisedPhone('', False)

    raw = raw.strip()

    try:
        parsed = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException:
        return NormalisedPhone(raw, False)

    if not phonenumbers.is_valid_number(parsed):
        return NormalisedPhone(raw, False)

    return NormalisedPhone(
        phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164),
        True,
    )
