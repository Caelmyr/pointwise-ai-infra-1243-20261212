"""Validate assignment documents before the receiving desk opens a manifest."""

from ..cargo.contracts import CONTAINER, VOYAGE
from ..wire.contracts import CODECS
from .contracts import MANIFEST, MAX_BOXES, MAX_GENERATION, TERMINAL, Plan, Position, RosterError, Terminal


def checked_terminal(value: object) -> Terminal:
    if not isinstance(value, dict) or value.keys() != {'terminal', 'encoding', 'containers'}:
        raise RosterError('terminal requires terminal, encoding and containers')
    name, encoding, boxes = value['terminal'], value['encoding'], value['containers']
    if not isinstance(name, str) or TERMINAL.fullmatch(name) is None:
        raise RosterError('terminal must be Q1 through Q9')
    if encoding not in CODECS.values():
        raise RosterError(f'{name}: unrecognized encoding')
    if not isinstance(boxes, list) or not 0 < len(boxes) <= MAX_BOXES:
        raise RosterError(f'{name}: invalid number of containers')
    if any(not isinstance(box, str) or not CONTAINER.fullmatch(box) for box in boxes):
        raise RosterError(f'{name}: invalid container identifier')
    return Terminal(name, encoding, tuple(boxes))


def checked_plan(value: object) -> Plan:
    if not isinstance(value, dict) or value.keys() != {'manifest', 'voyage', 'generation', 'terminals'}:
        raise RosterError('plan requires manifest, voyage, generation and terminals')
    manifest, voyage, generation = value['manifest'], value['voyage'], value['generation']
    if not isinstance(manifest, str) or not MANIFEST.fullmatch(manifest):
        raise RosterError('invalid manifest identifier')
    if not isinstance(voyage, str) or not VOYAGE.fullmatch(voyage):
        raise RosterError('invalid voyage')
    if type(generation) is not int or not 0 < generation <= MAX_GENERATION:
        raise RosterError('generation must be a positive integer')
    source = value['terminals']
    if not isinstance(source, list) or not 0 < len(source) <= 9:
        raise RosterError('plan requires between one and nine terminal assignments')
    terminals = sorted((checked_terminal(item) for item in source), key=lambda item: item.name)
    if len({item.name for item in terminals}) != len(terminals):
        raise RosterError('duplicate terminal')
    boxes = [box for terminal in terminals for box in terminal.boxes]
    if len(boxes) > MAX_BOXES or len(set(boxes)) != len(boxes):
        raise RosterError('container identifiers must be unique and within the plan capacity')
    return Plan(manifest, voyage, generation, tuple(terminals))


def positions(plan: Plan) -> dict[str, Position]:
    return {box: Position(terminal.name, sequence, terminal.encoding)
            for terminal in plan.terminals for sequence, box in enumerate(terminal.boxes, 1)}
