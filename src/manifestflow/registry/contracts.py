"""Persistent plans, inspections, and active manifest pointers."""

from dataclasses import dataclass

from ..roster.contracts import Plan

POLICIES = ('per_box_first', 'whole_voyage_wait')
DEFAULT_POLICY = 'per_box_first'


class UnknownManifest(LookupError):
    pass


class UnknownAttempt(LookupError):
    pass


class RegistryConflict(ValueError):
    pass


class PolicyError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RepairRequest:
    manifest: str
    digest: str
    start: int
    end: int
    replacement: bytes

    def __post_init__(self) -> None:
        if not isinstance(self.digest, str) or not self.digest:
            raise ValueError('repair requires the original receipt digest')
        if not isinstance(self.replacement, bytes):
            raise ValueError('replacement must be raw bytes')
        if type(self.start) is not int or type(self.end) is not int or self.start < 0 or self.end <= self.start:
            raise ValueError('repair range must be a non-empty half-open interval')


@dataclass(frozen=True, slots=True)
class Submission:
    report: dict
    replayed: bool
    active_manifest: str | None
    active_digest: str | None

    def document(self) -> dict:
        return dict(inspection=self.report, replayed=self.replayed,
                    active_manifest=self.active_manifest, active_digest=self.active_digest)


@dataclass(frozen=True, slots=True)
class RepairOutcome:
    report: dict
    patch: dict
    replayed: bool
    adopted: bool
    active_manifest: str | None
    active_digest: str | None

    def document(self) -> dict:
        return dict(repaired=True, adopted=self.adopted, replayed=self.replayed,
                    patch=self.patch, inspection=self.report,
                    active_manifest=self.active_manifest, active_digest=self.active_digest)


@dataclass(frozen=True, slots=True)
class ActiveManifest:
    plan: Plan
    report: dict
    receipt_digest: str | None = None

    @property
    def digest(self) -> str:
        """The stored receipt digest; permits and seals reference this row."""
        return self.receipt_digest or self.report['digest']

    @property
    def effective_digest(self) -> str:
        """The report identity after accepted repairs."""
        return self.report['digest']

    def document(self) -> dict:
        return {'plan': self.plan.document(), 'inspection': self.report,
                'effective_digest': self.effective_digest}
