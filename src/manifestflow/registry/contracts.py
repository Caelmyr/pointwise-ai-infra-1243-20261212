"""Persistent plans, inspections, and active manifest pointers."""

from dataclasses import dataclass

from ..roster.contracts import Plan


class UnknownManifest(LookupError):
    pass


class UnknownAttempt(LookupError):
    pass


class RegistryConflict(ValueError):
    pass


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
class ActiveManifest:
    plan: Plan
    report: dict

    @property
    def digest(self) -> str:
        return self.report['digest']

    def document(self) -> dict:
        return {'plan': self.plan.document(), 'inspection': self.report}
