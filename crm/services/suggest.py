"""Proposing a mapping from one sample payload.

The model runs here and nowhere else: once, when a lead source is first
connected, with a person looking at what came back. Everything it suggests is
checked against the pasted sample before anyone sees it, and saving is a
separate deliberate call — the model never writes configuration.

An absent key disables this one endpoint. Ingest, replay and every other route
keep working with no key at all, which is why this was built last.
"""

import json
from typing import Literal, NamedTuple

from django.conf import settings
from openai import OpenAI, OpenAIError, RateLimitError
from pydantic import BaseModel, Field

from crm.constants import (
    CUSTOM_FIELD_PREFIX,
    MAPPABLE_CLIENT_FIELDS,
    MAX_SAMPLE_PAYLOAD_BYTES,
)
from crm.services.mapping import (
    MISSING,
    MappingError,
    as_text,
    check_mapping,
    resolve,
)

INSTRUCTIONS = f"""
You map one third party's lead payload onto a fixed set of CRM fields.

Return one rule per field you can confidently locate. For each rule give the
destination, the path to the value inside the payload, a confidence between 0
and 1, and one short sentence of reasoning.

Destinations are exactly: {', '.join(sorted(MAPPABLE_CLIENT_FIELDS))}.
Anything else worth keeping uses "{CUSTOM_FIELD_PREFIX}<Field Name>", for
example "{CUSTOM_FIELD_PREFIX}Property Reference".

A path is built from exactly three steps, and nothing else exists:
  enquirer.fullName                     go into a named key
  values[0]                             take a numbered item from a list
  field_data[name=full_name].values[0]  find the list item whose key equals
                                        a value, then carry on

The key inside the brackets may itself be a path, so
form_response.answers[field.ref=name_q].text is valid. Matching is exact
string equality: there is no quoting, no wildcards and no operators.

Prefer matching a list item by a key over taking it by position, because the
order a source sends its fields in is rarely guaranteed.

Only propose a path that genuinely exists in the sample you were given. Leave
a field out rather than guessing at it.
""".strip()


class ProposedRule(BaseModel):
    destination: str = Field(
        description='A canonical field name, or custom:<Field Name>.'
    )
    path: str = Field(description='Where to find the value in the payload.')
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(description='One short sentence.')


class ProposedMapping(BaseModel):
    rules: list[ProposedRule]


class CheckedRule(NamedTuple):
    destination: str
    path: str
    confidence: float
    reason: str
    verdict: Literal['accepted', 'rejected']
    rejected_because: str = ''


class Suggestion(NamedTuple):
    """What came back, and what survived checking it."""

    mapping: dict
    accepted: list
    rejected: list
    usage: dict


class SuggestionUnavailable(RuntimeError):
    """The model could not be reached, or said something unusable."""


class RateLimited(SuggestionUnavailable):
    """The upstream account is being throttled — here, waiting actually helps."""


class SampleTooLarge(ValueError):
    """A sample payload is one lead, not a database export."""


class NotASample(ValueError):
    """A bare string or a list cannot be mapped, so there is nothing to ask."""


def suggest_mapping(payload):
    """Ask the model for a mapping, then check every rule it proposed."""
    if not isinstance(payload, dict):
        raise NotASample(
            'A sample must be a JSON object — one lead, exactly as the source '
            'sends it.'
        )

    encoded = json.dumps(payload)
    if len(encoded.encode()) > MAX_SAMPLE_PAYLOAD_BYTES:
        raise SampleTooLarge(
            f'A sample must be under {MAX_SAMPLE_PAYLOAD_BYTES // 1024}KB. '
            'Paste one lead, not an export.'
        )

    proposal, usage = _ask_the_model(encoded)
    checked = _resolve_conflicts([_check(rule, payload) for rule in proposal.rules])

    accepted = [rule for rule in checked if rule.verdict == 'accepted']
    rejected = [rule for rule in checked if rule.verdict == 'rejected']

    return Suggestion(
        mapping={rule.destination: rule.path for rule in accepted},
        accepted=accepted,
        rejected=rejected,
        usage=usage,
    )


def _ask_the_model(encoded_payload):
    if not settings.OPENAI_API_KEY:
        raise SuggestionUnavailable(
            'No OPENAI_API_KEY is configured, so mapping suggestions are '
            'turned off. Every other endpoint is unaffected.'
        )

    client = OpenAI(
        api_key=settings.OPENAI_API_KEY,
        timeout=settings.OPENAI_TIMEOUT_SECONDS,
    )

    try:
        response = client.responses.parse(
            model=settings.OPENAI_MODEL,
            instructions=INSTRUCTIONS,
            input=encoded_payload,
            text_format=ProposedMapping,
        )
    except RateLimitError as exc:
        raise RateLimited(
            'The model is rate limited. Wait a moment and try again.'
        ) from exc
    except OpenAIError as exc:
        # Deliberately not interpolating the upstream message. Some auth and
        # quota errors quote the API key back, and this text ends up in
        # whatever logs the caller keeps.
        raise SuggestionUnavailable(
            f'The model could not be reached ({type(exc).__name__}).'
        ) from exc

    proposal = response.output_parsed
    if proposal is None:
        raise SuggestionUnavailable('The model returned nothing usable.')

    return proposal, _usage(response)


def _usage(response):
    """Exact token counts, so what this costs is measured rather than guessed."""
    usage = getattr(response, 'usage', None)
    if usage is None:
        return {}

    return {
        'input_tokens': getattr(usage, 'input_tokens', None),
        'output_tokens': getattr(usage, 'output_tokens', None),
        'total_tokens': getattr(usage, 'total_tokens', None),
    }


def _check(rule, payload):
    """Hold every proposal against the sample before anyone sees it.

    A model can suggest a path that reads perfectly and is not there. Checking
    costs nothing and means a broken suggestion never reaches the person who
    is about to save it.
    """
    fields = {
        'destination': rule.destination,
        'path': rule.path,
        'confidence': rule.confidence,
        'reason': rule.reason,
    }

    try:
        check_mapping({rule.destination: rule.path})
    except MappingError as exc:
        return CheckedRule(**fields, verdict='rejected', rejected_because=str(exc))

    found = resolve(payload, rule.path)
    if found is MISSING:
        return CheckedRule(
            **fields,
            verdict='rejected',
            rejected_because='That path does not resolve against this sample.',
        )

    # A custom field holds any JSON. A canonical one holds text, so a path
    # landing on an object or a list is useless there — catching it now beats
    # letting it be silently unresolved on every future lead.
    if not rule.destination.startswith(CUSTOM_FIELD_PREFIX) and as_text(found) is None:
        return CheckedRule(
            **fields,
            verdict='rejected',
            rejected_because='That path leads to an object or a list, not a value.',
        )

    return CheckedRule(**fields, verdict='accepted')


def _resolve_conflicts(checked):
    """One destination, one path.

    A lookup holds a single path per destination, so building it with a dict
    comprehension would silently drop a rule. The model's own confidences are
    compared against each other here — reasonable in a way that trusting an
    absolute threshold would not be. First wins on a tie.
    """
    winners = {}
    for rule in checked:
        if rule.verdict != 'accepted':
            continue
        current = winners.get(rule.destination)
        if current is None or rule.confidence > current.confidence:
            winners[rule.destination] = rule

    resolved = []
    for rule in checked:
        if rule.verdict == 'accepted' and winners.get(rule.destination) is not rule:
            resolved.append(rule._replace(
                verdict='rejected',
                rejected_because=(
                    f'A higher-confidence rule already claims '
                    f'"{rule.destination}".'
                ),
            ))
        else:
            resolved.append(rule)

    return resolved
