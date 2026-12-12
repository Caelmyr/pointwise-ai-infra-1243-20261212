"""The receiving desk shared by command-line operators and the HTTP service."""

from collections.abc import Iterable
from pathlib import Path
from tempfile import TemporaryDirectory

from ..clearance.contracts import Presentation, Redemption, Scope
from ..clearance.service import Gate
from ..intake.service import inspect
from ..registry.contracts import RepairRequest
from ..registry.service import Register
from ..roster.contracts import Plan
from ..roster.service import changes, slot_assignments
from ..terminal.service import rehearsal


class Desk:
    def __init__(self, database: str | Path):
        self.register = Register(database)
        self.gate = Gate(self.register)

    def add(self, plan: Plan) -> dict:
        created = self.register.register(plan)
        active = self.register.active()
        return dict(created=created, plan=plan.document(), fingerprint=plan.fingerprint, assignments=slot_assignments(plan),
                    coverage_change=changes(active.plan, plan) if active and active.plan != plan else None)

    def submit(self, manifest: str, chunks: Iterable[bytes]) -> dict:
        plan = self.register.plan(manifest)
        return self.register.record(inspect(plan, chunks)).document()

    def repair(self, manifest: str, digest: str, start: int, end: int, replacement: bytes) -> dict:
        request = RepairRequest(manifest, digest, start, end, replacement)
        return self.register.repair(request).document()

    def inspection(self, manifest: str, digest: str | None = None, effective: bool = False) -> dict:
        """Stored receipts are immutable; ``effective`` folds in accepted patches."""
        if effective:
            return self.register.lookup_effective(manifest, digest)
        return self.register.lookup(manifest, digest)

    def active(self) -> dict:
        current = self.register.active()
        return dict(active=current.document() if current is not None else None, policy=self.register.policy())

    def policy(self) -> dict:
        return dict(policy=self.register.policy())

    def set_policy(self, policy: str) -> dict:
        return dict(policy=self.register.set_policy(policy))

    def permit(self, voyage: str, manifest: str, container: str) -> dict:
        return self.gate.permit(Scope(voyage, manifest), container).document()

    def seal(self, voyage: str, manifest: str) -> dict:
        return self.gate.seal(Scope(voyage, manifest)).document()

    def reserve(self, permit_id: str, voyage: str, manifest: str, container: str) -> dict:
        return self.gate.reserve(Presentation(permit_id, voyage, manifest, container)).document()

    def redeem(self, appointment_id: str, voyage: str, manifest: str, container: str) -> dict:
        return self.gate.redeem(Redemption(appointment_id, voyage, manifest, container)).document()

    def verify(self, permit_id: str, voyage: str, manifest: str, container: str) -> dict:
        return self.gate.verify(Presentation(permit_id, voyage, manifest, container)).document()

    def audit(self, manifest: str) -> dict:
        return self.gate.audit(manifest)


def demo(read_size: int) -> dict:
    if not 1 <= read_size <= 65536:
        raise ValueError('read size must be 1..65536')
    example = rehearsal()
    older, newer = example.previous.plan, example.current.plan
    old_box = next(iter(older.boxes))
    box = 'CNCU2100001'
    with TemporaryDirectory(prefix='manifestflow-') as temp:
        path = Path(temp) / 'receive.sqlite'
        desk = Desk(path)
        desk.add(older)
        desk.add(newer)
        desk.submit(older.manifest, example.previous.packets)
        damaged = example.damaged()
        hold = desk.submit(newer.manifest, (damaged[i:i + read_size] for i in range(0, len(damaged), read_size)))
        before = dict(previous_permit=desk.permit(older.voyage, older.manifest, old_box),
                      new_permit=desk.permit(newer.voyage, newer.manifest, box),
                      new_seal=desk.seal(newer.voyage, newer.manifest))
        start, end = example.missing_range()
        patched = desk.repair(newer.manifest, hold['inspection']['digest'], start, end, example.replacement())
        after = dict(permit=desk.permit(newer.voyage, newer.manifest, box),
                     seal=desk.seal(newer.voyage, newer.manifest))
        reopened = Desk(path)
        return dict(partial=hold, before=before, repair=patched, after=after,
                    reopened=reopened.audit(newer.manifest))
