import unittest

from manifestflow.cargo.service import encode
from manifestflow.intake.contracts import MAX_UPLOAD, IntakeError
from manifestflow.intake.service import inspect
from manifestflow.terminal.traffic import rehearsal


class TestIntake(unittest.TestCase):
    def setUp(self):
        self.case = rehearsal()
        self.plan = self.case.current.plan
        self.packets = self.case.current.packets

    def test_slice_independence_and_local_recovery(self):
        damaged = self.case.damaged()
        small = inspect(self.plan, (bytes([byte]) for byte in damaged)).report()
        large = inspect(self.plan, (damaged,)).report()
        self.assertEqual(small, large)
        self.assertFalse(small['complete'])
        self.assertEqual(small['faults'][0]['range'], list(self.case.missing_range()))
        q2 = next(row for row in small['accepted'] if row['terminal'] == 'Q2')
        self.assertEqual(q2['range'][0], self.case.missing_range()[1])
        self.assertEqual(small['receiver_notes']['unique_unconfirmed'], 1)

    def test_exact_packet_replay_keeps_earliest_range_and_totals(self):
        baseline = inspect(self.plan, self.packets)
        repeated = inspect(self.plan, (*self.packets, self.packets[0]))
        self.assertTrue(repeated.complete)
        self.assertEqual(repeated.accepted, baseline.accepted)
        self.assertEqual(repeated.cargo_totals, baseline.cargo_totals)
        self.assertEqual(repeated.duplicates[0].span.start, baseline.size)
        self.assertNotEqual(repeated.digest, baseline.digest)

    def test_conflicting_identity_blocks_both_candidates(self):
        modified = encode('Q1', 1, 'utf-8', dict(voyage='V778', container='CNCU2100001',
                                                destination='Changed', gross_kg=18000))
        report = inspect(self.plan, (*self.packets, modified)).report()
        self.assertFalse(report['complete'])
        self.assertEqual(report['conflicts'][0]['first'], [0, len(self.packets[0])])
        self.assertEqual(report['missing'][0]['container'], 'CNCU2100001')
        self.assertEqual(report['receiver_notes']['inspection_bytes']['disputed'], len(self.packets[0]) + len(modified))
        self.assertNotIn('CNCU2100001', [record['container'] for record in report['accepted']])

    def test_transport_reorder_keeps_same_roster_but_not_same_physical_offsets(self):
        forward = inspect(self.plan, self.packets)
        backward = inspect(self.plan, reversed(self.packets))
        self.assertTrue(forward.complete and backward.complete)
        self.assertEqual([row.cargo for row in forward.accepted], [row.cargo for row in backward.accepted])
        self.assertNotEqual(forward.accepted[0].span, backward.accepted[0].span)

    def test_bounded_total_input_and_empty_attempt(self):
        empty = inspect(self.plan, ())
        self.assertFalse(empty.complete)
        self.assertEqual(len(empty.missing), 4)
        with self.assertRaisesRegex(IntakeError, 'upload exceeds'):
            inspect(self.plan, (b'X' * (MAX_UPLOAD + 1),))

    def test_reason_totals_mark_failed_terminal_after_valid_following_frame(self):
        report = inspect(self.plan, [self.case.damaged()]).report()
        notes = report['receiver_notes']
        self.assertEqual(notes['rejects_by_reason'], {'crc': 1})
        q2, q3 = notes['terminal_receipts'][1:]
        self.assertEqual((q2['verified'], q2['rejected']), (1, 0))
        self.assertEqual((q3['verified'], q3['rejected']), (0, 1))
        self.assertEqual(report['cargo_totals']['gross_kg'], 54000)

    def test_unframed_and_truncated_bytes_are_counted_once(self):
        source = b'noise' + self.packets[0] + self.packets[1][:25]
        result = inspect(self.plan, [source[:3], b'', source[3:]]).report()
        totals = result['receiver_notes']['inspection_bytes']
        self.assertEqual(totals['verified'], len(self.packets[0]))
        self.assertEqual(totals['rejected'], 30)
        self.assertEqual(totals['disputed'], 0)
        self.assertEqual(sum(totals.values()), len(source))
        self.assertEqual(result['receiver_notes']['unassigned_faults'], 1)

    def test_reject_nonbyte_chunk(self):
        with self.assertRaisesRegex(IntakeError, 'chunks must be bytes'):
            inspect(self.plan, ['raw text'])
