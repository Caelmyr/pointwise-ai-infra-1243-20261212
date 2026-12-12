"""Interpret one CRC-verified payload without guessing its codec or fields."""

import json
import unicodedata

from .contracts import (
    CONTAINER, MAX_DESTINATION, MAX_GROSS_KG, REQUIRED_FIELDS, VOYAGE, Cargo, InvalidCargo,
)


def object_fields(pairs: list[tuple[str, object]]) -> dict:
    fields: dict = {}
    for name, value in pairs:
        if name in fields:
            raise InvalidCargo('duplicate_field')
        fields[name] = value
    return fields


def invalid_constant(value: str) -> None:
    raise InvalidCargo('non_finite_number')


def destination_text(value: object) -> bool:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_DESTINATION:
        return False
    # Escaped tabs and newlines are allowed in interchange text. Lone
    # surrogates cannot be exported as valid UTF-8.
    return all(ch in '\t\n' or unicodedata.category(ch) not in {'Cc', 'Cs'} for ch in value)


def verify(value: object) -> Cargo:
    if not isinstance(value, dict) or value.keys() != REQUIRED_FIELDS:
        raise InvalidCargo('declaration_fields')
    voyage, container = value['voyage'], value['container']
    destination, gross_kg = value['destination'], value['gross_kg']
    if not isinstance(voyage, str) or VOYAGE.fullmatch(voyage) is None:
        raise InvalidCargo('voyage_field')
    if not isinstance(container, str) or CONTAINER.fullmatch(container) is None:
        raise InvalidCargo('container_field')
    if not destination_text(destination):
        raise InvalidCargo('destination_field')
    if type(gross_kg) is not int or not 1 <= gross_kg <= MAX_GROSS_KG:
        raise InvalidCargo('weight_field')
    return Cargo(voyage, container, destination, gross_kg)


def decode(payload: bytes, encoding: str) -> Cargo:
    try:
        text = payload.decode(encoding)
    except UnicodeDecodeError as exc:
        raise InvalidCargo('invalid_encoded_text') from exc
    try:
        value = json.loads(text, object_pairs_hook=object_fields, parse_constant=invalid_constant)
    except InvalidCargo:
        raise
    except (ValueError, RecursionError) as exc:
        raise InvalidCargo('invalid_json') from exc
    return verify(value)


def destination_label(value: str) -> str:
    """Canonical display key for the weight report, preserving source text on declarations."""
    compatible = unicodedata.normalize('NFKC', value)
    # Terminal systems may use unusual whitespace width; group those dispatch
    # labels together for the cargo summary while retaining the wire evidence.
    return ' '.join(compatible.split()) or value.strip()
