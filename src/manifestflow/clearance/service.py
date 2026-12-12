"""Check active coverage and issue formal gate records in one transaction.

Two gap policies are persisted in the register:

``per_box_first``
    While a newer generation is incomplete, a box that already has verified
    evidence may receive a *temporary inspection permit*.  One inspection
    reservation may be redeemed per such box.  The old voyage keeps its own
    permits and reservations for accounting.
``whole_voyage_wait``
    Only the active, complete generation can issue permits or reservations;
    a newer incomplete generation waits, including its verified boxes.

Neither policy issues a formal permit or a whole-voyage seal for a manifest
that still has missing, failed or conflicting evidence.
"""

from ..intake.repair import patched_report
from ..registry.contracts import ActiveManifest
from ..registry.service import Register
from . import journal
from .contracts import Decision, Presentation, Redemption, Scope, Verification, check_container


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


def _report_matches_plan(report: dict, plan) -> bool:
    return (report.get('manifest'), report.get('voyage'), report.get('generation'), report.get('plan_fingerprint')) == (
        plan.manifest, plan.voyage, plan.generation, plan.fingerprint)


class Gate:
    def __init__(self, register: Register):
        self.register = register

    # -- issuance ---------------------------------------------------------
    def permit(self, scope: Scope, container: str) -> Decision:
        check_container(container)
        with self.register.transaction(write=True) as db:
            plan = self.register.plan_in(db, scope.manifest)
            active = self.register.active_in(db)
            reason = block_reason(active, scope)
            if plan.voyage != scope.voyage:
                return Decision('issued', reason='wrong_voyage')
            if container not in plan.boxes:
                return Decision('issued', reason='container_out_of_scope')
            if reason is None:
                record, replayed = journal.permit(db, plan, container, active.digest, 'formal')
                return Decision('issued', {'voyage': scope.voyage, 'kind': 'formal', **record}, replayed=replayed)
            policy = self.register._policy_in(db)
            if policy != 'per_box_first':
                return Decision('issued', reason=reason)
            if active is not None and plan.generation <= active.plan.generation:
                return Decision('issued', reason=reason)
            source = self._verified_source(db, plan, container)
            if source is None:
                return Decision('issued', reason='no_verified_evidence')
            record, replayed = journal.permit(db, plan, container, source, 'temporary')
            return Decision('issued', {'voyage': scope.voyage, 'kind': 'temporary', **record}, replayed=replayed)

    def _verified_source(self, db, plan, container: str) -> str | None:
        """Return the newest receipt digest that verified this box, if any."""
        rows = db.execute('SELECT digest FROM inspections WHERE manifest=? ORDER BY received DESC',
                          (plan.manifest,))
        for row in rows:
            original = self.register._report_in(db, plan.manifest, row['digest'])
            patches = self.register.repairs_in(db, plan.manifest, row['digest'])
            report = patched_report(plan, original, patches) if patches else original
            if not _report_matches_plan(report, plan):
                continue
            if any(entry['container'] == container and entry.get('voyage') == plan.voyage
                   for entry in report.get('accepted') or ()):
                return row['digest']
        return None

    def seal(self, scope: Scope) -> Decision:
        with self.register.transaction(write=True) as db:
            plan = self.register.plan_in(db, scope.manifest)
            active = self.register.active_in(db)
            reason = block_reason(active, scope)
            if reason:
                return Decision('sealed', reason=reason)
            record, replayed = journal.seal(db, plan, active.digest)
            return Decision('sealed', {'voyage': scope.voyage, **record}, replayed=replayed)

    # -- reservations -----------------------------------------------------
    def reserve(self, presentation: Presentation) -> Decision:
        """Reserve one inspection appointment against a currently valid permit."""
        with self.register.transaction(write=True) as db:
            record = journal.presented(db, presentation.permit_id)
            if record is None:
                return Decision('reserved', reason='permit_unknown')
            if not journal.same_claim(record, presentation):
                return Decision('reserved', reason='permit_claim_mismatch')
            reason = self._permit_stale(db, record, presentation.scope(), record['container'])
            if reason:
                return Decision('reserved', reason=reason)
            existing = journal.appointment_for(db, record['manifest'], record['container'])
            if existing is not None:
                replayed = True
                return Decision('reserved', {'voyage': presentation.voyage, **existing}, replayed=replayed)
            appointment, _ = journal.reserve(db, record, record['source_digest'])
            return Decision('reserved', {'voyage': presentation.voyage, **appointment})

    def _permit_stale(self, db, record: dict, scope: Scope, container: str) -> str | None:
        """A permit can back a new reservation only while its evidence is current."""
        plan = self.register.plan_in(db, record['manifest'])
        if plan.voyage != scope.voyage:
            return 'wrong_voyage'
        if plan.generation != record['generation'] or container not in plan.boxes:
            return 'permit_claim_mismatch'
        active = self.register.active_in(db)
        if record['kind'] == 'formal':
            if active is None or record['source_digest'] != active.digest:
                return 'permit_evidence_inactive'
            return None
        # Temporary inspection permits are only meaningful during a gap.
        if self.register._policy_in(db) != 'per_box_first':
            return 'temporary_permit_disabled'
        if active is not None and plan.generation <= active.plan.generation:
            return 'temporary_permit_expired'
        if self._verified_source(db, plan, container) != record['source_digest']:
            return 'permit_evidence_inactive'
        return None

    def redeem(self, redemption: Redemption) -> Decision:
        """Redeem a reserved inspection appointment exactly once."""
        with self.register.transaction(write=True) as db:
            record = journal.appointment(db, redemption.appointment_id)
            if record is None:
                return Decision('redeemed', reason='appointment_unknown')
            if (record['voyage'], record['manifest'], record['container']) != (
                    redemption.voyage, redemption.manifest, redemption.container):
                return Decision('redeemed', reason='appointment_claim_mismatch')
            if redemption.purpose != 'inspection' or record['purpose'] != 'inspection':
                return Decision('redeemed', reason='unsupported_purpose')
            appointment, replayed = journal.redeem(db, redemption.appointment_id, record['source_digest'])
            return Decision('redeemed', {'voyage': redemption.voyage, **appointment}, replayed=replayed)

    # -- read-back --------------------------------------------------------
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
                          if record['kind'] == 'formal' and record['source_digest'] == source_digest]
            data.update(
                voyage=plan.voyage,
                generation=plan.generation,
                policy=self.register._policy_in(db),
                active=is_active,
                active_digest=source_digest,
                permit_count=len([record for record in permits if record['kind'] == 'formal']),
                temporary_permit_containers=[record['container'] for record in permits if record['kind'] == 'temporary'],
                current_permit_containers=qualifying,
                appointment_count=len(data['appointments']),
                current_seal=bool(seal is not None and seal['source_digest'] == source_digest),
            )
            return data

    def verify(self, presentation: Presentation) -> Verification:
        """Read back a permit, never issuing or widening one."""
        with self.register.transaction() as db:
            record = journal.presented(db, presentation.permit_id)
            if record is None:
                return Verification(False, 'permit_unknown')
            if (record['manifest'], record['container'], record['voyage'], record['purpose']) != (
                    presentation.manifest, presentation.container, presentation.voyage, presentation.purpose):
                return Verification(False, 'permit_claim_mismatch')
            issued_plan = self.register.plan_in(db, presentation.manifest)
            if issued_plan.voyage != presentation.voyage:
                return Verification(False, 'wrong_voyage')
            if issued_plan.generation != record['generation']:
                return Verification(False, 'permit_generation_mismatch')
            record = {key: record[key] for key in record}
            record.update(voyage=presentation.voyage, kind=record['kind'])
            appointment = journal.appointment_for(db, record['manifest'], record['container'])
            if appointment is not None and appointment['status'] == 'redeemed' \
                    and appointment['permit_id'] == record['permit_id']:
                return Verification(True, None, record, appointment)
            active = self.register.active_in(db)
            reason = block_reason(active, presentation.scope())
            if reason:
                return Verification(False, reason, record, appointment)
            if record['kind'] == 'formal':
                if record['source_digest'] != active.digest:
                    return Verification(False, 'permit_evidence_inactive', record, appointment)
                return Verification(True, None, record, appointment)
            if self._permit_stale(db, record, presentation.scope(), record['container']):
                return Verification(False, 'permit_evidence_inactive', record, appointment)
            return Verification(True, None, record, appointment)
