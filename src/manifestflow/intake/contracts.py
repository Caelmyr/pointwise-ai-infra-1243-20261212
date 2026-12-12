"""Inspection evidence stored alongside a transmission, including all rejects."""

from dataclasses import dataclass

from ..cargo.contracts import Evidence
from ..wire.contracts import Fault


@dataclass(frozen=True, slots=True)
class Inspection:
    manifest: str
    voyage: str
    generation: int
    plan_fingerprint: str
    digest: str
    size: int
    accepted: tuple[Evidence, ...]
    missing: tuple[dict, ...]
    faults: tuple[Fault, ...]
    duplicates: tuple[Evidence, ...]
    conflicts: tuple[dict, ...]
    receiver_notes: dict
    cargo_totals: dict

    @property
    def complete(self) -> bool:
        return not (self.missing or self.faults or self.conflicts)

    def report(self) -> dict:
        return dict(
            manifest=self.manifest, voyage=self.voyage, generation=self.generation,
            plan_fingerprint=self.plan_fingerprint, digest=self.digest, size=self.size,
            complete=self.complete, accepted=[item.report() for item in self.accepted],
            missing=list(self.missing), faults=[item.report() for item in self.faults],
            duplicates=[item.report() for item in self.duplicates], conflicts=list(self.conflicts),
            receiver_notes=self.receiver_notes, cargo_totals=self.cargo_totals,
        )


class IntakeError(ValueError):
    """A transmission exceeded its receiving limits."""


MAX_UPLOAD = 16 * 1024 * 1024
MAX_EVENTS = 60_000


@dataclass(slots=True)
class TerminalReceipt:
    declared: int = 0
    verified: int = 0
    resent: int = 0
    rejected: int = 0
    disputed: int = 0

    def document(self, terminal: str) -> dict:
        return dict(terminal=terminal, declared=self.declared, verified=self.verified,
                    resent=self.resent, rejected=self.rejected, disputed=self.disputed,
                    unconfirmed=self.declared - self.verified)
