"""Check active coverage and issue formal gate records in one transaction."""

from ..registry.contracts import ActiveManifest
from ..registry.service import Register
from . import journal
from .contracts import Decision, Presentation, Scope, Verification, check_container


def block_reason(active: ActiveManifest | None, scope: Scope) -> str | None:
    if active is None:
        return 'no_active_manifest'
    plan, report = active.plan, active.report
    if plan.manifest != scope.manifest:
        return 'manifest_not_active'
    if plan.voyage != scope.voyage:
        return 'wrong_voyage'
    if not report.get('complete') or any(report.get(key) for key in ('missing', 'faults', 'conflicts')):
        return 'manifest_incomplete'
    if (report.get('manifest'), report.get('voyage'), report.get('generation')) != (plan.manifest, plan.voyage, plan.generation):
        return 'evidence_roster_mismatch'
    if report.get('plan_fingerprint') != plan.fingerprint:
        return 'evidence_roster_mismatch'
    evidence = [(row['terminal'], row['sequence'], row['container'], row['voyage']) for row in report['accepted']]
    expected = {(terminal, sequence, box, plan.voyage) for (terminal, sequence), box in plan.slots().items()}
    if len(evidence) != len(expected) or set(evidence) != expected:
        return 'evidence_roster_mismatch'
    return None


class Gate:
    def __init__(self, register: Register):
        self.register = register

    def permit(self, scope: Scope, container: str) -> Decision:
        check_container(container)
        with self.register.transaction(write=True) as db:
            active = self.register.active_in(db)
            reason = block_reason(active, scope)
            if reason:
                return Decision('issued', reason=reason)
            if container not in active.plan.boxes:
                return Decision('issued', reason='container_out_of_scope')
            record, replayed = journal.permit(db, scope.manifest, container, active.digest)
            return Decision('issued', {'voyage': scope.voyage, 'kind': 'formal', **record}, replayed=replayed)

    def seal(self, scope: Scope) -> Decision:
        with self.register.transaction(write=True) as db:
            active = self.register.active_in(db)
            reason = block_reason(active, scope)
            if reason:
                return Decision('sealed', reason=reason)
            record, replayed = journal.seal(db, scope.manifest, active.digest)
            return Decision('sealed', {'voyage': scope.voyage, **record}, replayed=replayed)

    def audit(self, manifest: str) -> dict:
        with self.register.transaction() as db:
            plan = self.register.plan_in(db, manifest)
            active = self.register.active_in(db)
            data = journal.audit(db, manifest)
            permits = data['permits']
            seal = data['seal']
            is_active = active is not None and active.plan.manifest == manifest
            source_digest = active.digest if is_active else None
            qualifying = [record['container'] for record in permits
                          if record['source_digest'] == source_digest]
            data.update(
                voyage=plan.voyage,
                generation=plan.generation,
                active=is_active,
                active_digest=source_digest,
                permit_count=len(permits),
                current_permit_containers=qualifying,
                current_seal=bool(seal is not None and seal['source_digest'] == source_digest),
            )
            return data

    def verify(self, presentation: Presentation) -> Verification:
        """Read back an issued permit without issuing a permit or changing its scope."""
        with self.register.transaction() as db:
            record = journal.presented(db, presentation.permit_id)
            if record is None:
                return Verification(False, 'permit_unknown')
            if not journal.same_claim(record, presentation):
                return Verification(False, 'permit_claim_mismatch')
            issued_plan = self.register.plan_in(db, presentation.manifest)
            if issued_plan.voyage != presentation.voyage:
                return Verification(False, 'wrong_voyage')
            record.update(voyage=presentation.voyage, kind='formal')
            active = self.register.active_in(db)
            reason = block_reason(active, presentation.scope())
            if reason:
                return Verification(False, reason, record)
            if record['source_digest'] != active.digest:
                return Verification(False, 'permit_evidence_inactive', record)
            return Verification(True, None, record)
