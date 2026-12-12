"""Choose unambiguous coverage of the terminal roster."""

from collections import Counter

from ..cargo.contracts import Evidence
from ..roster.service import AssignmentIndex
from ..wire.contracts import Fault
from .contracts import TerminalReceipt


class Coverage:
    def __init__(self, assignment: AssignmentIndex):
        self.assignment = assignment
        self.approved: dict[tuple[str, int], Evidence] = {}
        self.blocked: dict[tuple[str, int], Evidence] = {}
        self.duplicates: list[Evidence] = []
        self.faults: list[Fault] = []
        self.conflicts: list[dict] = []

    def consume(self, item: Evidence | Fault) -> None:
        if isinstance(item, Fault):
            self.faults.append(item)
            return
        reason = self.assignment.reason(item)
        if reason:
            self.faults.append(Fault(reason, item.span, item.header))
            return
        slot = item.header.terminal, item.header.sequence
        if slot in self.blocked:
            self._conflict(self.blocked[slot], item)
            return
        first = self.approved.get(slot)
        if first is None:
            self.approved[slot] = item
        elif item.digest == first.digest:
            self.duplicates.append(item)
        else:
            self.blocked[slot] = self.approved.pop(slot)
            self._conflict(first, item)

    def _conflict(self, first: Evidence, later: Evidence) -> None:
        self.conflicts.append(dict(terminal=first.header.terminal, sequence=first.header.sequence,
                                   container=first.cargo.container, first=first.span.pair(),
                                   conflicting=later.span.pair()))

    def accepted(self) -> tuple[Evidence, ...]:
        return tuple(self.approved[key] for key in sorted(self.approved))

    def missing(self) -> tuple[dict, ...]:
        return tuple(self.assignment.missing(self.approved))

    def terminal_receipts(self) -> list[dict]:
        by_terminal = {name: TerminalReceipt() for name in self.assignment.encodings}
        for terminal, _ in self.assignment.expected:
            by_terminal[terminal].declared += 1
        for terminal, _ in self.approved:
            by_terminal[terminal].verified += 1
        for terminal, _ in self.blocked:
            by_terminal[terminal].disputed += 1
        for duplicate in self.duplicates:
            by_terminal[duplicate.header.terminal].resent += 1
        for fault in self.faults:
            if fault.header is not None and fault.header.terminal in by_terminal:
                by_terminal[fault.header.terminal].rejected += 1
        return [receipt.document(name) for name, receipt in sorted(by_terminal.items())]

    def receiver_notes(self) -> dict:
        reasons = Counter(fault.reason for fault in self.faults)
        if self.conflicts:
            reasons['conflicting_slot'] = len(self.conflicts)
        return dict(terminal_receipts=self.terminal_receipts(),
                    unassigned_faults=sum(fault.header is None or fault.header.terminal not in self.assignment.encodings
                                          for fault in self.faults),
                    rejects_by_reason=dict(sorted(reasons.items())),
                    unique_unconfirmed=len(self.assignment.expected) - len(self.approved))
