"""Expose normalized plans and describe mismatches at assigned positions."""

from collections.abc import Iterable
import json

from ..cargo.contracts import Evidence
from .contracts import Plan, Reassignment, RosterError
from .validate import checked_plan, positions


def load(value: object) -> Plan:
    return checked_plan(value)


def parse(text: str) -> Plan:
    def unique(pairs: list[tuple[str, object]]) -> dict:
        obj: dict = {}
        for key, value in pairs:
            if key in obj:
                raise RosterError(f'duplicate plan field: {key}')
            obj[key] = value
        return obj

    try:
        return checked_plan(json.loads(text, object_pairs_hook=unique))
    except (json.JSONDecodeError, RecursionError) as exc:
        raise RosterError('plan must be a JSON document') from exc


class AssignmentIndex:
    def __init__(self, plan: Plan):
        self.voyage = plan.voyage
        self.expected = plan.slots()
        self.encodings = {terminal.name: terminal.encoding for terminal in plan.terminals}

    def reason(self, row: Evidence) -> str | None:
        if row.cargo.voyage != self.voyage:
            return 'wrong_voyage'
        header = row.header
        slot = header.terminal, header.sequence
        if slot not in self.expected:
            return 'unassigned_slot'
        if self.encodings[header.terminal] != header.encoding:
            return 'terminal_encoding'
        if self.expected[slot] != row.cargo.container:
            return 'unassigned_container'
        return None

    def missing(self, approved: Iterable[tuple[str, int]]) -> list[dict]:
        return [dict(terminal=terminal, sequence=sequence, container=self.expected[terminal, sequence])
                for terminal, sequence in sorted(self.expected.keys() - set(approved))]


def changes(previous: Plan, upcoming: Plan) -> dict:
    """Container assignments that will change desk coverage on activation."""
    old, new = positions(previous), positions(upcoming)
    common = old.keys() & new.keys()
    moved = [Reassignment(box, old[box], new[box]).document()
             for box in sorted(common) if old[box] != new[box]]
    return dict(previous=previous.manifest, upcoming=upcoming.manifest,
                previous_generation=previous.generation, upcoming_generation=upcoming.generation,
                voyage_changes=previous.voyage != upcoming.voyage,
                added=[{'container': box, **new[box].document()} for box in sorted(new.keys() - old.keys())],
                removed=[{'container': box, **old[box].document()} for box in sorted(old.keys() - new.keys())],
                reassigned=moved, unchanged=len(common) - len(moved),
                terminal_changes=terminal_changes(previous, upcoming))


def terminal_changes(old: Plan, new: Plan) -> list[dict]:
    """Changes in advertised encoding or coverage size for the dispatcher."""
    by_name_old = {terminal.name: terminal for terminal in old.terminals}
    by_name_new = {terminal.name: terminal for terminal in new.terminals}
    notices = []
    for name in sorted(by_name_old.keys() | by_name_new.keys()):
        former, latter = by_name_old.get(name), by_name_new.get(name)
        if former == latter:
            continue
        old_boxes = set(former.boxes) if former else set()
        new_boxes = set(latter.boxes) if latter else set()
        notices.append(dict(terminal=name, kept_count=len(old_boxes & new_boxes),
                            incoming_count=len(new_boxes - old_boxes),
                            outgoing_count=len(old_boxes - new_boxes), previous_count=len(former.boxes) if former else 0,
                            next_count=len(latter.boxes) if latter else 0,
                            previous_encoding=former.encoding if former else None,
                            next_encoding=latter.encoding if latter else None))
    return notices


def slot_assignments(plan: Plan) -> list[dict]:
    return [dict(container=container, **position.document())
            for container, position in positions(plan).items()]
