"""Validate a byte-range replacement and merge it into the original receipt.

A repair never rewrites the original transmission.  It records the exact
absolute half-open range that was replaced, the digest of the replacement and
the single frame that the replacement decoded to.  The effective receipt is a
new, deterministic view over the original evidence plus every accepted patch;
the original row (including its CRC fault) stays queryable by its digest.
"""

from collections import Counter
from hashlib import sha256
import json

from ..cargo.contracts import Cargo, Evidence
from ..cargo.service import interpret, summary
from ..roster.contracts import Plan, compact_json
from ..wire.contracts import CODECS, Fault, Frame, Header, Span
from ..wire.service import scan

REPAIRABLE = frozenset({'crc', 'unknown_encoding', 'terminal_address'})
MAX_REPLACEMENT = 4096 + 17


class RepairRejected(ValueError):
    """A replacement cannot advance the adopted range."""

    def __init__(self, reason: str, detail: str):
        self.reason = reason
        super().__init__(f'{reason}: {detail}')


def _codec(encoding: str | None) -> int:
    for tag, name in CODECS.items():
        if name == encoding:
            return tag
    raise ValueError(f'unknown encoding: {encoding}')


def _slot(plan: Plan, terminal: str, sequence: int) -> str | None:
    return plan.slots().get((terminal, sequence))


def _find_fault(report: dict, start: int, end: int) -> dict:
    for fault in report.get('faults') or ():
        if fault.get('range') == [start, end]:
            return fault
    raise RepairRejected('range_not_fault', f'[{start}, {end}) is not a rejected range')


def validate(plan: Plan, report: dict, start: int, end: int, replacement: bytes) -> tuple[dict, dict]:
    """Return the absolute evidence row and patch metadata for one replacement."""
    if report.get('repaired_from'):
        raise RepairRejected('original_not_transmission', 'repairs target the original receipt')
    if type(start) is not int or type(end) is not int or start < 0 or end <= start:
        raise RepairRejected('invalid_range', 'range must be a non-empty half-open interval')
    if end - start != len(replacement):
        raise RepairRejected('replacement_length', f'expected {end - start} bytes, got {len(replacement)}')
    if len(replacement) > MAX_REPLACEMENT:
        raise RepairRejected('replacement_length', 'replacement exceeds one frame')
    fault = _find_fault(report, start, end)
    if fault.get('reason') not in REPAIRABLE:
        raise RepairRejected('range_not_repairable', f'{fault.get("reason")} is not a bounded frame fault')
    if fault.get('reason') == 'crc' and not fault.get('bounded_frame'):
        raise RepairRejected('range_not_repairable', 'CRC failure does not bound a complete frame')
    terminal, sequence = fault.get('terminal'), fault.get('sequence')
    if not isinstance(terminal, str) or type(sequence) is not int:
        raise RepairRejected('range_not_repairable', 'rejected range has no terminal identity')

    events = list(scan([replacement]))
    if len(events) != 1 or not isinstance(events[0], Frame):
        reason = events[0].reason if events and isinstance(events[0], Fault) else 'not_single_frame'
        raise RepairRejected('replacement_invalid', reason)
    frame = events[0]
    if frame.span.pair() != [0, len(replacement)]:
        raise RepairRejected('replacement_length', 'replacement must be exactly one frame')

    header = frame.header
    if (header.terminal, header.sequence) != (terminal, sequence):
        raise RepairRejected('replacement_identity', 'terminal address or sequence changed')
    if fault.get('encoding') is not None and header.encoding != fault.get('encoding'):
        raise RepairRejected('replacement_identity', 'frame encoding changed')
    expected_encoding = {item.name: item.encoding for item in plan.terminals}.get(header.terminal)
    if expected_encoding != header.encoding:
        raise RepairRejected('terminal_encoding', 'frame encoding differs from the registered terminal')
    expected_box = _slot(plan, header.terminal, header.sequence)
    if expected_box is None:
        raise RepairRejected('unassigned_slot', 'replacement is not an assigned terminal position')

    evidence = interpret(frame)
    if isinstance(evidence, Fault):
        raise RepairRejected('replacement_invalid', evidence.reason)
    if evidence.cargo.voyage != plan.voyage:
        raise RepairRejected('wrong_voyage', 'replacement declares a different voyage')
    if evidence.cargo.container != expected_box:
        raise RepairRejected('unassigned_container', 'replacement declares a different container')

    row = {**evidence.report(), 'range': [start, end], 'repaired': True, 'repair_reason': fault['reason']}
    patch = dict(terminal=terminal, sequence=sequence, container=expected_box,
                 range=[start, end], reason=fault['reason'],
                 replacement_digest=sha256(replacement).hexdigest(),
                 frame_digest=frame.digest, replacement_size=len(replacement))
    return row, patch


def effective_digest(original_digest: str, patches: list[dict]) -> str:
    forked = {'original': original_digest,
              'repairs': [[patch['start'], patch['end'], patch['frame_digest']]
                          for patch in sorted(patches, key=lambda item: item['start'])]}
    return sha256(compact_json(forked).encode('utf-8')).hexdigest()


def _row_evidence(row: dict) -> Evidence:
    header = Header(_codec(row['encoding']), row['terminal'], row['sequence'], 0)
    cargo = Cargo(row['voyage'], row['container'], row['destination'], row['gross_kg'])
    span = Span(*row['range'])
    return Evidence(cargo, header, span, row['digest'])


def _receipts(plan: Plan, accepted: list[dict], faults: list[dict], duplicates: list[dict], conflicts: list[dict]) -> list[dict]:
    by_terminal = {terminal.name: dict(terminal=terminal.name, declared=0) for terminal in plan.terminals}
    for terminal in plan.terminals:
        by_terminal[terminal.name]['declared'] = len(terminal.boxes)
    events = [(row['terminal'], 'verified') for row in accepted]
    events += [(row['terminal'], 'resent') for row in duplicates]
    events += [(row.get('terminal'), 'rejected') for row in faults]
    for terminal, key in events:
        if terminal in by_terminal:
            by_terminal[terminal][key] = by_terminal[terminal].get(key, 0) + 1
    result = []
    for name in sorted(by_terminal):
        row = by_terminal[name]
        for key in ('verified', 'resent', 'rejected', 'disputed'):
            row.setdefault(key, 0)
        row['unconfirmed'] = row['declared'] - row['verified']
        result.append(row)
    return result


def patched_report(plan: Plan, original: dict, patches: list[dict]) -> dict:
    """Overlay accepted patches on the original report without moving any range."""
    accepted = [dict(row) for row in original.get('accepted') or ()]
    faults = [dict(row) for row in original.get('faults') or ()]
    duplicates = [dict(row) for row in original.get('duplicates') or ()]
    conflicts = [dict(row) for row in original.get('conflicts') or ()]
    patched_ranges = {(patch['start'], patch['end']) for patch in patches}

    approved: dict[tuple[str, int], dict] = {}
    for row in accepted:
        approved[(row['terminal'], row['sequence'])] = row
    for patch in sorted(patches, key=lambda item: item['start']):
        row = json.loads(patch['evidence'])
        slot = (row['terminal'], row['sequence'])
        first = approved.get(slot)
        if first is None:
            approved[slot] = row
        elif first.get('digest') != row.get('digest'):
            approved.pop(slot, None)
            conflicts.append(dict(terminal=row['terminal'], sequence=row['sequence'], container=row['container'],
                                  first=first.get('range'), conflicting=row['range'], repaired=True))
        else:
            duplicates.append(row)

    expected = plan.slots()
    missing = [dict(terminal=terminal, sequence=sequence, container=container)
               for (terminal, sequence), container in sorted(expected.items())
               if (terminal, sequence) not in approved]
    remaining = [fault for fault in faults if tuple(fault['range']) not in patched_ranges]
    merged = [approved[key] for key in sorted(approved)]

    bytes_by_range = dict(original.get('receiver_notes', {}).get('inspection_bytes') or {})
    if bytes_by_range:
        patched_bytes = sum(end - start for start, end in patched_ranges)
        bytes_by_range['verified'] = bytes_by_range.get('verified', 0) + patched_bytes
        bytes_by_range['rejected'] = max(0, bytes_by_range.get('rejected', 0) - patched_bytes)

    reasons = Counter(fault.get('reason') for fault in remaining)
    reasons.pop(None, None)
    for conflict in conflicts:
        if conflict.get('repaired'):
            reasons['conflicting_slot'] += 1
    notes = dict(
        terminal_receipts=_receipts(plan, merged, remaining, duplicates, conflicts),
        unassigned_faults=sum(fault.get('terminal') not in {t.name for t in plan.terminals} for fault in remaining),
        rejects_by_reason=dict(sorted(reasons.items())),
        unique_unconfirmed=len(expected) - len(approved),
        inspection_bytes=bytes_by_range,
    )
    report = dict(original)
    report.update(
        digest=effective_digest(original['digest'], patches),
        accepted=merged, missing=missing, faults=remaining, duplicates=duplicates, conflicts=conflicts,
        receiver_notes=notes, cargo_totals=summary(_row_evidence(row) for row in merged),
        complete=not (missing or remaining or conflicts),
        repaired_from=original['digest'],
        repairs=[dict(range=[patch['start'], patch['end']], terminal=row['terminal'],
                       sequence=row['sequence'], container=row['container'],
                       reason=row.get('repair_reason', 'repaired'), frame_digest=patch['frame_digest'],
                       replacement_digest=patch['replacement_digest'])
                 for patch, row in ((patch, json.loads(patch['evidence']))
                                    for patch in sorted(patches, key=lambda item: item['start']))],
    )
    return report
