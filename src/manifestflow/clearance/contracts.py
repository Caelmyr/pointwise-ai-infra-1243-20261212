"""Requests and decisions at the staffed port gate."""

from dataclasses import dataclass
import re

from ..cargo.contracts import CONTAINER, VOYAGE
from ..roster.contracts import MANIFEST

PERMIT_ID = re.compile(r'permit-[0-9a-f]{24}')


@dataclass(frozen=True, slots=True)
class Scope:
    voyage: str
    manifest: str

    def __post_init__(self) -> None:
        if not isinstance(self.voyage, str) or not VOYAGE.fullmatch(self.voyage):
            raise ValueError('invalid voyage')
        if not isinstance(self.manifest, str) or not MANIFEST.fullmatch(self.manifest):
            raise ValueError('invalid manifest')


def check_container(container: str) -> None:
    if not isinstance(container, str) or not CONTAINER.fullmatch(container):
        raise ValueError('invalid container')


@dataclass(frozen=True, slots=True)
class Decision:
    action: str
    record: dict | None = None
    reason: str | None = None
    replayed: bool = False

    def document(self) -> dict:
        if self.record is None:
            return {self.action: False, 'reason': self.reason}
        key = 'permit' if self.action == 'issued' else 'seal'
        return {self.action: True, key: self.record, 'replayed': self.replayed}


@dataclass(frozen=True, slots=True)
class Presentation:
    permit_id: str
    voyage: str
    manifest: str
    container: str

    def __post_init__(self) -> None:
        Scope(self.voyage, self.manifest)
        check_container(self.container)
        if not isinstance(self.permit_id, str) or PERMIT_ID.fullmatch(self.permit_id) is None:
            raise ValueError('invalid permit ID')

    def scope(self) -> Scope:
        return Scope(self.voyage, self.manifest)


@dataclass(frozen=True, slots=True)
class Verification:
    permitted: bool
    reason: str | None
    record: dict | None = None

    def document(self) -> dict:
        return dict(permitted=self.permitted, reason=self.reason, permit=self.record)
