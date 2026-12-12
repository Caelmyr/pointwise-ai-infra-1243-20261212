"""Inspect and fingerprint bytes in one pass over the terminal submission."""

from collections.abc import Iterable, Iterator
from hashlib import sha256
from typing import BinaryIO

from ..cargo.service import declarations, summary
from ..roster.contracts import Plan
from ..roster.service import AssignmentIndex
from ..wire.service import DEFAULT_READ, reads, scan
from .contracts import MAX_EVENTS, MAX_UPLOAD, Inspection, IntakeError
from .coverage import Coverage


class Meter:
    def __init__(self, chunks: Iterable[bytes]):
        self.chunks = chunks
        self.digest = sha256()
        self.size = 0

    def blocks(self) -> Iterator[bytes]:
        for part in self.chunks:
            if not isinstance(part, bytes):
                raise IntakeError('upload chunks must be bytes')
            if not part:
                continue
            self.size += len(part)
            if self.size > MAX_UPLOAD:
                raise IntakeError(f'upload exceeds {MAX_UPLOAD} bytes')
            self.digest.update(part)
            yield part


def inspect(plan: Plan, chunks: Iterable[bytes]) -> Inspection:
    meter = Meter(chunks)
    coverage = Coverage(AssignmentIndex(plan))
    for number, event in enumerate(declarations(scan(meter.blocks())), 1):
        if number > MAX_EVENTS:
            raise IntakeError(f'upload exceeds {MAX_EVENTS} frame events')
        coverage.consume(event)
    accepted = coverage.accepted()
    notes = coverage.receiver_notes()
    adopted_bytes = sum(item.span.end - item.span.start for item in accepted)
    resent_bytes = sum(item.span.end - item.span.start for item in coverage.duplicates)
    rejected_bytes = sum(item.span.end - item.span.start for item in coverage.faults)
    # Other bytes include both sides of any unresolved conflicts. Keep byte
    # counts separate from counts of distinct terminal positions.
    notes['inspection_bytes'] = {
        'verified': adopted_bytes,
        'identical_resends': resent_bytes,
        'rejected': rejected_bytes,
        'disputed': meter.size - adopted_bytes - resent_bytes - rejected_bytes,
    }
    return Inspection(
        manifest=plan.manifest, voyage=plan.voyage, generation=plan.generation,
        plan_fingerprint=plan.fingerprint, digest=meter.digest.hexdigest(), size=meter.size,
        accepted=accepted, missing=coverage.missing(), faults=tuple(coverage.faults),
        duplicates=tuple(coverage.duplicates), conflicts=tuple(coverage.conflicts),
        receiver_notes=notes, cargo_totals=summary(accepted),
    )


def file_inspection(plan: Plan, source: BinaryIO, read_size: int = DEFAULT_READ) -> Inspection:
    return inspect(plan, reads(source, read_size))
