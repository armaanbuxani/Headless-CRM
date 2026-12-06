"""Turning one third party's payload into our shape.

A mapping is a lookup of destination -> path into the payload. The three path
shapes below are the only three ways JSON can hide a value, which is why a new
lead source is a row in a table rather than a deploy.

Nothing here touches the database or a request: every function takes plain
dictionaries and returns plain dictionaries.
"""

from typing import NamedTuple

from crm.constants import CUSTOM_FIELD_PREFIX, MAPPABLE_CLIENT_FIELDS


class MappingError(ValueError):
    """A mapping or a path that could never work."""


class PathSyntaxError(MappingError):
    """A path that cannot even be read, let alone followed."""


class _Missing:
    """A path that led nowhere.

    Deliberately not None: a payload can legitimately contain null, and the
    mapping helper has to tell "the field is empty" apart from "the field is
    not there" when it checks a suggestion against a sample.
    """

    def __repr__(self):
        return 'MISSING'


MISSING = _Missing()


class MappedLead(NamedTuple):
    """What one payload became.

    unresolved is the point of this type — without it a half-broken mapping
    produces a client with blank fields and no explanation.
    """

    fields: dict
    custom_fields: dict
    unresolved: list


def parse_path(path):
    """Break a path into the steps that make it up.

    Each step is one of:
        ('key', 'enquirer')               go into a named box
        ('index', 0)                      take a numbered item from a list
        ('match', 'field.ref', 'name_q')  find the list item that matches

    The scan tracks brackets rather than splitting on dots, because the dot in
    'answers[field.ref=name_q]' belongs to the match, not to the path.
    """
    steps = []
    name = ''
    position = 0

    while position < len(path):
        char = path[position]

        if char == '.':
            if name:
                steps.append(('key', name))
                name = ''
            position += 1
        elif char == '[':
            if name:
                steps.append(('key', name))
                name = ''
            closing = path.find(']', position)
            if closing == -1:
                raise PathSyntaxError(f'Unclosed "[" in "{path}".')
            steps.append(_bracket_step(path[position + 1:closing], path))
            position = closing + 1
        else:
            name += char
            position += 1

    if name:
        steps.append(('key', name))

    if not steps:
        raise PathSyntaxError('A path cannot be empty.')

    return steps


def _bracket_step(inside, path):
    if '=' in inside:
        key, _, wanted = inside.partition('=')
        if not key or not wanted:
            raise PathSyntaxError(
                f'A match needs a key and a value, got "[{inside}]" in "{path}".'
            )
        return ('match', key, wanted)

    if not inside.isdigit():
        raise PathSyntaxError(
            f'"[{inside}]" in "{path}" is neither a position nor a key=value match.'
        )

    return ('index', int(inside))


def resolve(payload, path):
    """Follow one path into a payload.

    Returns the value found, or MISSING if any step leads nowhere. A step
    failing is ordinary — most leads miss something — so it is an answer
    rather than an exception.
    """
    current = payload

    for step in parse_path(path):
        current = _take_step(current, step)
        if current is MISSING:
            return MISSING

    return current


def _take_step(current, step):
    kind = step[0]

    if kind == 'key':
        if not isinstance(current, dict):
            return MISSING
        return current.get(step[1], MISSING)

    if kind == 'index':
        if not isinstance(current, list) or step[1] >= len(current):
            return MISSING
        return current[step[1]]

    if not isinstance(current, list):
        return MISSING

    # The key being matched on is itself a path, resolved inside each
    # candidate. That recursion is why [name=full_name] and
    # [field.ref=name_q] cost exactly the same to support.
    _, key, wanted = step
    for item in current:
        found = resolve(item, key)
        if found is not MISSING and as_text(found) == wanted:
            return item

    return MISSING


def as_text(value):
    """A scalar as text, or None for anything that does not belong in a field.

    Typeform sends a budget as a number, so 2500000 becomes "2500000". An
    object, a list or a null returns None — a dictionary in a name field is
    worse than a blank one.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return str(value)
    return None


def apply_mapping(payload, mapping):
    """Run a whole mapping over one payload."""
    fields = {}
    custom_fields = {}
    unresolved = []

    for destination, path in mapping.items():
        is_custom = destination.startswith(CUSTOM_FIELD_PREFIX)

        # Saving an adapter rejects an unknown destination, so reaching this
        # means a row predates that check. Report it rather than handing 2.4
        # a field name that Client does not have.
        if not is_custom and destination not in MAPPABLE_CLIENT_FIELDS:
            unresolved.append(destination)
            continue

        value = resolve(payload, path)
        if value is MISSING or value is None:
            unresolved.append(destination)
            continue

        if is_custom:
            custom_fields[destination[len(CUSTOM_FIELD_PREFIX):]] = value
            continue

        text = as_text(value)
        if text is None or not text.strip():
            # Present but useless. Reported rather than stored, so a client
            # is never named three spaces.
            unresolved.append(destination)
            continue

        fields[destination] = text.strip()

    return MappedLead(fields, custom_fields, unresolved)


def check_mapping(mapping):
    """Raise MappingError if this mapping could never work.

    Called when an adapter is saved, so a typo is refused on the spot rather
    than quietly producing nameless clients at three in the morning.
    """
    if not isinstance(mapping, dict):
        raise MappingError(
            'Must be an object of {"destination": "path.into.payload"}.'
        )

    for destination, path in mapping.items():
        _check_destination(destination)

        if not isinstance(path, str) or not path.strip():
            raise MappingError(
                f'Path for "{destination}" must be a non-empty string.'
            )

        parse_path(path)


def _check_destination(destination):
    if destination.startswith(CUSTOM_FIELD_PREFIX):
        if not destination[len(CUSTOM_FIELD_PREFIX):].strip():
            raise MappingError(f'"{destination}" needs a custom field name.')
        return

    if destination not in MAPPABLE_CLIENT_FIELDS:
        allowed = ', '.join(sorted(MAPPABLE_CLIENT_FIELDS))
        raise MappingError(
            f'"{destination}" is not a field an adapter may set. '
            f'Use one of {allowed}, or {CUSTOM_FIELD_PREFIX}<Name>.'
        )
