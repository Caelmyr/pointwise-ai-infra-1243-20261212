from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest

from manifestflow.clearance.contracts import Presentation, Scope
from manifestflow.clearance.service import Gate, block_reason
from manifestflow.intake.service import inspect
from manifestflow.registry.contracts import ActiveManifest
from manifestflow.registry.service import Register
from manifestflow.terminal.traffic import rehearsal


class TestClearance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'gate.sqlite'
        self.register = Register(self.path)
        self.gate = Gate(self.register)
        self.case = rehearsal()
        self.old, self.new = self.case.previous.plan, self.case.current.plan
        self.register.register(self.old)
        self.register.register(self.new)
        self.scope = Scope(self.new.voyage, self.new.manifest)
        self.box = 'CNCU2100001'

    def activate(self):
        self.register.record(inspect(self.new, self.case.current.packets))

    def test_seal_requires_complete_evidence_independently_of_active_selection(self):
        inspection = inspect(self.new, [self.case.damaged()])
        bad_claim = {**inspection.report(), 'complete': True}
        self.assertEqual(block_reason(ActiveManifest(self.new, bad_claim), self.scope), 'manifest_incomplete')
        missing_evidence = {**bad_claim, 'missing': [], 'faults': []}
        self.assertEqual(block_reason(ActiveManifest(self.new, missing_evidence), self.scope), 'evidence_roster_mismatch')
        self.assertIsNone(block_reason(ActiveManifest(self.new, inspect(self.new, self.case.current.packets).report()), self.scope))

    def test_out_of_scope_actions_are_not_written(self):
        self.activate()
        wrong = Scope('V777', self.new.manifest)
        self.assertEqual(self.gate.seal(wrong).reason, 'wrong_voyage')
        self.assertEqual(self.gate.permit(self.scope, 'CNCU2000000').reason, 'container_out_of_scope')
        self.assertEqual(self.gate.audit(self.new.manifest)['permits'], [])
        self.assertIsNone(self.gate.audit(self.new.manifest)['seal'])

    def test_retry_same_permit_and_seal_after_reopen(self):
        self.activate()
        initial = self.gate.permit(self.scope, self.box)
        sealed = self.gate.seal(self.scope)
        reopened = Gate(Register(self.path))
        permit_again = reopened.permit(self.scope, self.box)
        seal_again = reopened.seal(self.scope)
        self.assertTrue(permit_again.replayed and seal_again.replayed)
        self.assertEqual(initial.record, permit_again.record)
        self.assertEqual(sealed.record, seal_again.record)
        self.assertEqual(reopened.audit(self.new.manifest)['permit_count'], 1)

    def test_old_permit_can_be_read_historically_but_never_grants_fresh_access(self):
        self.register.record(inspect(self.old, self.case.previous.packets))
        scope = Scope(self.old.voyage, self.old.manifest)
        box = 'CNCU2000000'
        issued = self.gate.permit(scope, box).record
        claim = Presentation(issued['permit_id'], scope.voyage, scope.manifest, box)
        self.assertTrue(self.gate.verify(claim).permitted)
        self.activate()
        reopened = Gate(Register(self.path))
        retired = reopened.verify(claim)
        self.assertFalse(retired.permitted)
        self.assertEqual(retired.record, issued)
        self.assertEqual(reopened.audit(scope.manifest)['current_permit_containers'], [])
        self.assertEqual(reopened.audit(scope.manifest)['permit_count'], 1)

    def test_claim_mismatch_does_not_disclose_other_container_permit(self):
        self.activate()
        issued = self.gate.permit(self.scope, self.box).record
        claim = Presentation(issued['permit_id'], self.scope.voyage, self.scope.manifest, 'CNCU2100002')
        denied = self.gate.verify(claim)
        self.assertEqual(denied.reason, 'permit_claim_mismatch')
        self.assertIsNone(denied.record)

    def test_parallel_permit_issue_is_one_durable_row(self):
        self.activate()
        with ThreadPoolExecutor(max_workers=4) as workers:
            issues = list(workers.map(lambda _: self.gate.permit(self.scope, self.box), range(4)))
        self.assertEqual(sum(not item.replayed for item in issues), 1)
        self.assertEqual(len({item.record['permit_id'] for item in issues}), 1)
        self.assertEqual(self.gate.audit(self.new.manifest)['permit_count'], 1)

    def test_persisted_incomplete_evidence_cannot_authorize_even_if_pointer_is_incorrect(self):
        partial = inspect(self.new, [self.case.damaged()])
        self.register.record(partial)
        with self.register.transaction(write=True) as transaction:
            transaction.execute('INSERT INTO active_manifest VALUES (1, ?, ?)', (self.new.manifest, partial.digest))
        reopened = Gate(Register(self.path))
        self.assertEqual(reopened.permit(self.scope, self.box).reason, 'manifest_incomplete')
        self.assertEqual(reopened.seal(self.scope).reason, 'manifest_incomplete')
        self.assertEqual(reopened.audit(self.new.manifest)['permit_count'], 0)

    def test_complete_evidence_for_different_identity_is_not_adopted(self):
        report = inspect(self.new, self.case.current.packets).report()
        report['generation'] -= 1
        self.assertEqual(block_reason(ActiveManifest(self.new, report), self.scope), 'evidence_roster_mismatch')
