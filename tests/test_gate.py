"""Result B: the gate handles appointments and keeps them across a repair."""

from pathlib import Path
import tempfile
import unittest

from manifestflow.operations.service import Desk
from manifestflow.terminal.traffic import rehearsal

NEW_BOXES = ('CNCU2100001', 'CNCU2100002', 'CNCU2100003', 'CNCU2100004')
VERIFIED = ('CNCU2100001', 'CNCU2100002', 'CNCU2100003')
MISSING = 'CNCU2100004'
OLD_BOX = 'CNCU2000000'


class GateScenario(unittest.TestCase):
    policy = None

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'gate.sqlite'
        self.desk = Desk(self.path)
        if self.policy:
            self.desk.set_policy(self.policy)
        self.case = rehearsal()
        self.old, self.new = self.case.previous.plan, self.case.current.plan
        self.desk.add(self.old)
        self.old_submit = self.desk.submit(self.old.manifest, self.case.previous.packets)
        self.desk.add(self.new)
        self.start, self.end = self.case.missing_range()
        self.gap = self.desk.submit(self.new.manifest, [self.case.damaged()])
        self.digest = self.gap['inspection']['digest']

    def repair_and_reopen(self):
        outcome = self.desk.repair(self.new.manifest, self.digest, self.start, self.end, self.case.replacement())
        self.assertTrue(outcome['adopted'])
        self.desk = Desk(self.path)
        return outcome

    def formal_permit(self, box):
        return self.desk.permit(self.new.voyage, self.new.manifest, box)


class TestPerBoxFirst(GateScenario):
    policy = 'per_box_first'

    def test_gap_grants_temporary_permits_only_to_verified_boxes(self):
        permit = self.formal_permit('CNCU2100001')
        self.assertTrue(permit['issued'])
        self.assertEqual(permit['permit']['kind'], 'temporary')
        self.assertEqual(permit['permit']['generation'], self.new.generation)
        self.assertEqual(permit['permit']['source_digest'], self.digest)
        self.assertFalse(self.formal_permit(MISSING)['issued'])
        self.assertEqual(self.formal_permit(MISSING)['reason'], 'no_verified_evidence')
        # Neither a formal permit nor a whole-voyage seal is available in a gap.
        self.assertFalse(self.desk.seal(self.new.voyage, self.new.manifest)['sealed'])
        self.assertEqual(self.formal_permit(OLD_BOX)['reason'], 'container_out_of_scope')

    def test_gap_permits_are_idempotent_and_wrong_identity_is_refused(self):
        first = self.formal_permit('CNCU2100002')
        again = self.formal_permit('CNCU2100002')
        self.assertTrue(again['replayed'])
        self.assertEqual(first['permit']['permit_id'], again['permit']['permit_id'])
        self.assertEqual(self.desk.permit('V777', self.new.manifest, 'CNCU2100002')['reason'], 'wrong_voyage')
        self.assertEqual(self.desk.permit('V777', self.old.manifest, OLD_BOX)['issued'], True)

    def test_reservation_reads_its_receipt_after_repair_and_restart(self):
        permit = self.formal_permit('CNCU2100001')['permit']
        reserved = self.desk.reserve(permit['permit_id'], 'V778', self.new.manifest, 'CNCU2100001')
        self.assertTrue(reserved['reserved'])
        self.assertEqual(reserved['appointment']['status'], 'reserved')
        appointment = reserved['appointment']
        redeemed = self.desk.redeem(appointment['appointment_id'], 'V778', self.new.manifest, 'CNCU2100001')
        self.assertTrue(redeemed['redeemed'])
        self.assertEqual(redeemed['appointment']['status'], 'redeemed')
        receipt = redeemed['appointment']
        self.repair_and_reopen()
        # Re-presenting the redeemed permit finds the original appointment.
        shown = self.desk.verify(permit['permit_id'], 'V778', self.new.manifest, 'CNCU2100001')
        self.assertTrue(shown['permitted'])
        self.assertEqual(shown['appointment'], receipt)
        # It does not create a second reservation and keeps the original source.
        again = self.desk.reserve(permit['permit_id'], 'V778', self.new.manifest, 'CNCU2100001')
        self.assertFalse(again['reserved'])
        self.assertEqual(again['reason'], 'temporary_permit_expired')
        audit = self.desk.audit(self.new.manifest)
        self.assertEqual(audit['appointment_count'], 1)
        self.assertEqual(audit['appointments'][0]['source_digest'], self.digest)

    def test_second_temporary_permit_stays_unredeemed_and_stales(self):
        first = self.formal_permit('CNCU2100001')['permit']
        second = self.formal_permit('CNCU2100002')['permit']
        self.desk.reserve(first['permit_id'], 'V778', self.new.manifest, 'CNCU2100001')
        self.repair_and_reopen()
        # The unredeemed temporary permit belongs to the old generation's gap
        # and cannot claim a fresh appointment.
        stale = self.desk.reserve(second['permit_id'], 'V778', self.new.manifest, 'CNCU2100002')
        self.assertFalse(stale['reserved'])
        self.assertEqual(stale['reason'], 'temporary_permit_expired')
        shown = self.desk.verify(second['permit_id'], 'V778', self.new.manifest, 'CNCU2100002')
        self.assertFalse(shown['permitted'])

    def test_reservation_claims_and_purpose_are_independently_checked(self):
        permit = self.formal_permit('CNCU2100001')['permit']
        self.assertEqual(self.desk.reserve(permit['permit_id'], 'V778', self.new.manifest, 'CNCU2100002')['reason'],
                         'permit_claim_mismatch')
        self.assertEqual(self.desk.reserve(permit['permit_id'], 'V999', self.new.manifest, 'CNCU2100001')['reason'],
                         'permit_claim_mismatch')
        reserved = self.desk.reserve(permit['permit_id'], 'V778', self.new.manifest, 'CNCU2100001')['appointment']
        self.assertEqual(self.desk.redeem(reserved['appointment_id'], 'V778', self.new.manifest, 'CNCU2100002')['reason'],
                         'appointment_claim_mismatch')
        self.assertEqual(self.desk.redeem(reserved['appointment_id'], 'V778', self.old.manifest, 'CNCU2100001')['reason'],
                         'appointment_claim_mismatch')
        self.assertEqual(self.desk.redeem(reserved['appointment_id'], 'V778', self.new.manifest, 'CNCU2100001')
                         ['appointment']['status'], 'redeemed')

    def test_old_voyage_keeps_its_accounts_and_does_not_consume_new_eligibility(self):
        old_permit = self.desk.permit('V777', self.old.manifest, OLD_BOX)
        self.assertTrue(old_permit['issued'])
        self.assertEqual(old_permit['permit']['kind'], 'formal')
        old_appointment = self.desk.reserve(old_permit['permit']['permit_id'], 'V777', self.old.manifest, OLD_BOX)
        self.assertTrue(old_appointment['reserved'])
        self.desk.redeem(old_appointment['appointment']['appointment_id'], 'V777', self.old.manifest, OLD_BOX)
        self.repair_and_reopen()
        # The new boxes are still eligible for formal permits and seal.
        for box in NEW_BOXES:
            self.assertTrue(self.formal_permit(box)['issued'])
        self.assertTrue(self.desk.seal(self.new.voyage, self.new.manifest)['sealed'])
        # Old accounts remain readable but are inactive.
        self.assertTrue(self.desk.verify(old_permit['permit']['permit_id'], 'V777', self.old.manifest, OLD_BOX)['permitted'])

    def test_formal_permits_follow_repair_and_seal_once(self):
        # A temporary appointment never replaces the box's formal permit.
        temporary = self.formal_permit('CNCU2100001')['permit']
        self.desk.reserve(temporary['permit_id'], 'V778', self.new.manifest, 'CNCU2100001')
        self.repair_and_reopen()
        for box in NEW_BOXES:
            self.assertFalse(self.formal_permit(box)['permit']['kind'] == 'temporary')
        permit = self.formal_permit('CNCU2100001')
        self.assertTrue(permit['issued'])
        self.assertEqual(permit['permit']['kind'], 'formal')
        self.assertNotEqual(permit['permit']['permit_id'], temporary['permit_id'])
        # A formal permit does not reuse the earlier inspection appointment.
        self.assertTrue(self.desk.reserve(permit['permit']['permit_id'], 'V778', self.new.manifest, 'CNCU2100001')
                        ['appointment'])

    def test_formal_permit_and_seal_are_idempotent_after_reopen(self):
        self.repair_and_reopen()
        first = self.formal_permit('CNCU2100004')
        second = self.formal_permit('CNCU2100004')
        self.assertTrue(first['issued'] and second['replayed'])
        self.assertEqual(first['permit']['permit_id'], second['permit']['permit_id'])
        sealed = self.desk.seal(self.new.voyage, self.new.manifest)
        self.assertTrue(sealed['sealed'])
        self.desk = Desk(self.path)
        again = self.desk.seal(self.new.voyage, self.new.manifest)
        self.assertTrue(again['replayed'])
        self.assertEqual(again['seal'], sealed['seal'])
        audit = self.desk.audit(self.new.manifest)
        self.assertEqual(audit['permit_count'], 1)
        self.assertTrue(audit['current_seal'])


class TestWholeVoyageWait(GateScenario):
    policy = 'whole_voyage_wait'

    def test_gap_keeps_the_old_complete_manifest_for_appointments(self):
        self.assertFalse(self.formal_permit('CNCU2100001')['issued'])
        self.assertEqual(self.formal_permit('CNCU2100001')['reason'], 'manifest_not_active')
        old_permit = self.desk.permit('V777', self.old.manifest, OLD_BOX)['permit']
        appointment = self.desk.reserve(old_permit['permit_id'], 'V777', self.old.manifest, OLD_BOX)
        self.assertTrue(appointment['reserved'])
        self.assertEqual(self.desk.redeem(appointment['appointment']['appointment_id'], 'V777',
                                          self.old.manifest, OLD_BOX)['appointment']['status'], 'redeemed')
        self.assertFalse(self.desk.seal(self.new.voyage, self.new.manifest)['sealed'])

    def test_waiting_policy_persists_and_switches_after_repair(self):
        self.assertEqual(Desk(self.path).policy()['policy'], 'whole_voyage_wait')
        self.repair_and_reopen()
        self.assertEqual(self.desk.policy()['policy'], 'whole_voyage_wait')
        for box in NEW_BOXES:
            self.assertTrue(self.formal_permit(box)['issued'])
        self.assertTrue(self.desk.seal(self.new.voyage, self.new.manifest)['sealed'])

    def test_issued_but_unredeemed_old_permit_survives_restart(self):
        old_permit = self.desk.permit('V777', self.old.manifest, OLD_BOX)['permit']
        reserved = self.desk.reserve(old_permit['permit_id'], 'V777', self.old.manifest, OLD_BOX)
        self.assertEqual(reserved['appointment']['status'], 'reserved')
        self.desk = Desk(self.path)
        audit = self.desk.audit(self.old.manifest)
        self.assertEqual(len(audit['permits']), 1)
        self.assertEqual(audit['appointments'][0]['status'], 'reserved')
        redeemed = self.desk.redeem(audit['appointments'][0]['appointment_id'], 'V777', self.old.manifest, OLD_BOX)
        self.assertTrue(redeemed['redeemed'])


class TestPoliciesShareRules(GateScenario):
    policy = 'per_box_first'

    def test_unknown_permit_and_appointment_are_rejected(self):
        self.assertEqual(self.desk.reserve('permit-' + '0' * 24, 'V778', self.new.manifest, 'CNCU2100001')['reason'],
                         'permit_unknown')
        self.assertEqual(self.desk.redeem('appointment-' + '0' * 24, 'V778', self.new.manifest, 'CNCU2100001')['reason'],
                         'appointment_unknown')
        self.assertEqual(self.desk.verify('permit-' + '0' * 24, 'V778', self.new.manifest, 'CNCU2100001')['reason'],
                         'permit_unknown')

    def test_only_inspection_purpose_is_accepted(self):
        from manifestflow.clearance.contracts import Redemption
        permit = self.desk.permit('V777', self.old.manifest, OLD_BOX)['permit']
        appointment = self.desk.reserve(permit['permit_id'], 'V777', self.old.manifest, OLD_BOX)['appointment']
        # A structurally valid but unsupported purpose is denied, not reserved.
        denied = self.desk.gate.redeem(Redemption(appointment['appointment_id'], 'V777',
                                                  self.old.manifest, OLD_BOX, 'export'))
        self.assertFalse(denied.document()['redeemed'])
        self.assertEqual(denied.reason, 'unsupported_purpose')
        # The reservation is untouched and still redeemable for inspection.
        self.assertEqual(self.desk.redeem(appointment['appointment_id'], 'V777', self.old.manifest, OLD_BOX)
                         ['appointment']['purpose'], 'inspection')
