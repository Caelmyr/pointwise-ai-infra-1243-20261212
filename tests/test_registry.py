from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from manifestflow.intake.service import inspect
from manifestflow.registry.contracts import RegistryConflict, UnknownAttempt, UnknownManifest
from manifestflow.registry.service import Register
from manifestflow.terminal.traffic import rehearsal


class TestRegister(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'dispatch.sqlite'
        self.register = Register(self.path)
        self.case = rehearsal()
        self.old, self.new = self.case.previous.plan, self.case.current.plan
        self.register.register(self.old)
        self.register.register(self.new)
        self.old_input = inspect(self.old, self.case.previous.packets)
        self.complete = inspect(self.new, self.case.current.packets)
        self.partial = inspect(self.new, [self.case.damaged()])

    def test_register_idempotent_with_identity_and_generation_constraints(self):
        self.assertFalse(self.register.register(self.new))
        with self.assertRaises(RegistryConflict):
            self.register.register(replace(self.new, voyage='V900'))
        with self.assertRaises(RegistryConflict):
            self.register.register(replace(self.new, manifest='MFT-DUPLICATE'))
        self.assertEqual(self.register.plan(self.new.manifest), self.new)

    def test_partial_evidence_persists_without_advancing(self):
        self.register.record(self.old_input)
        receipt = self.register.record(self.partial)
        archived = Register(self.path)
        self.assertEqual(receipt.active_manifest, self.old.manifest)
        self.assertEqual(archived.lookup(self.new.manifest, self.partial.digest), self.partial.report())
        self.assertEqual(archived.active().plan, self.old)

    def test_late_old_generation_cannot_supersede_new_active_pointer(self):
        self.register.record(self.complete)
        receipt = self.register.record(self.old_input)
        self.assertEqual(receipt.active_manifest, self.new.manifest)
        self.assertEqual(receipt.active_digest, self.complete.digest)

    def test_retransmitting_old_bytes_does_not_modify_latest_or_authoritative_attempt(self):
        self.register.record(self.partial)
        self.register.record(self.complete)
        reissued = self.register.record(self.partial)
        self.assertTrue(reissued.replayed)
        self.assertEqual(reissued.active_digest, self.complete.digest)
        self.assertEqual(self.register.lookup(self.new.manifest)['digest'], self.complete.digest)
        alternative = inspect(self.new, reversed(self.case.current.packets))
        self.assertNotEqual(self.register.record(alternative).report['digest'], self.register.active().digest)

    def test_wrong_plan_fingerprint_rejected_and_transaction_keeps_no_attempt(self):
        with self.assertRaises(RegistryConflict):
            self.register.record(replace(self.partial, plan_fingerprint='wrong'))
        with self.assertRaises(UnknownAttempt):
            self.register.lookup(self.new.manifest)
        with self.assertRaises(UnknownManifest):
            self.register.plan('MFT-MISSING')

    def test_concurrent_identical_submission_creates_one_attempt(self):
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda _: Register(self.path).record(self.complete), range(4)))
        self.assertEqual(sum(not result.replayed for result in results), 1)
        self.assertEqual({result.active_digest for result in results}, {self.complete.digest})

    def test_register_rolls_back_after_write_error(self):
        # A failed transaction writes no transient dispatch rows.
        class Interrupted(Exception):
            pass
        with self.assertRaises(Interrupted):
            with self.register.transaction(write=True) as db:
                db.execute('DELETE FROM plans WHERE manifest=?', (self.old.manifest,))
                raise Interrupted
        self.assertEqual(Register(self.path).plan(self.old.manifest), self.old)

    def test_empty_register_has_no_active_and_no_synthetic_receipt(self):
        fresh = Register(self.path.with_name('empty.sqlite'))
        self.assertIsNone(fresh.active())
        self.assertTrue(fresh.register(self.new))
        self.assertIsNone(fresh.active())
        with self.assertRaises(UnknownAttempt):
            fresh.lookup(self.new.manifest)
