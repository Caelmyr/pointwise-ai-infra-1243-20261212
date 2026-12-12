"""Result A: a repair completes the same original transmission by byte range."""

import json
from pathlib import Path
import tempfile
import unittest

from manifestflow.intake.repair import RepairRejected, patched_report, validate
from manifestflow.intake.service import inspect
from manifestflow.operations.contracts import RequestError, Upload
from manifestflow.operations.dispatch import dispatch
from manifestflow.operations.service import Desk
from manifestflow.registry.contracts import RegistryConflict, RepairRequest
from manifestflow.terminal.traffic import rehearsal
from io import BytesIO


class RepairCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'repair.sqlite'
        self.desk = Desk(self.path)
        self.case = rehearsal()
        self.old, self.new = self.case.previous.plan, self.case.current.plan
        self.desk.add(self.old)
        self.desk.submit(self.old.manifest, self.case.previous.packets)
        self.desk.add(self.new)
        self.damaged = self.case.damaged()
        self.start, self.end = self.case.missing_range()
        self.replacement = self.case.replacement()
        self.partial = self.desk.submit(self.new.manifest, [self.damaged])
        self.digest = self.partial['inspection']['digest']

    def repair(self, **overrides):
        fields = dict(manifest=self.new.manifest, digest=self.digest,
                      start=self.start, end=self.end, replacement=self.replacement)
        fields.update(overrides)
        return self.desk.repair(**fields)


class TestRangeRepair(RepairCase):
    def test_repair_from_new_process_covers_q3_with_original_ranges_intact(self):
        # A fresh Desk models the operator's process exiting after the first receipt.
        outcome = self.repair()
        self.assertTrue(outcome['repaired'])
        self.assertTrue(outcome['adopted'])
        self.assertFalse(outcome['replayed'])
        report = outcome['inspection']
        self.assertTrue(report['complete'])
        self.assertEqual(report['digest'].__len__(), 64)
        self.assertEqual(report['repaired_from'], self.digest)
        self.assertEqual(report['repairs'][0]['range'], [self.start, self.end])
        self.assertEqual(report['repairs'][0]['container'], 'CNCU2100004')
        self.assertEqual(report['repairs'][0]['terminal'], 'Q3')
        self.assertEqual(report['repairs'][0]['sequence'], 1)
        self.assertEqual(report['repairs'][0]['reason'], 'crc')

        rows = {row['container']: row for row in report['accepted']}
        self.assertEqual(set(rows), set(self.new.boxes))
        # Undamaged boxes keep exactly the fields, identity and byte ranges
        # that the first receipt observed, including the frame after the gap.
        original = {row['container']: row for row in self.partial['inspection']['accepted']}
        for box in ('CNCU2100001', 'CNCU2100002', 'CNCU2100003'):
            self.assertEqual(rows[box], original[box])
        self.assertEqual(rows['CNCU2100003']['range'][0], self.end)
        self.assertEqual(rows['CNCU2100004']['range'], [self.start, self.end])
        self.assertEqual(report['cargo_totals'], inspect(self.new, self.case.current.packets).report()['cargo_totals'])
        self.assertEqual(outcome['active_manifest'], self.new.manifest)

        # The original receipt, including its CRC reject, is still readable.
        stored = self.desk.inspection(self.new.manifest, self.digest)
        self.assertFalse(stored['complete'])
        self.assertEqual(stored['faults'][0]['reason'], 'crc')
        self.assertNotIn('repaired_from', stored)

    def test_replacement_fields_are_checked_before_adoption(self):
        wrong_encoding = bytearray(self.replacement)
        rows = {row.cargo.container: row for row in inspect(self.new, self.case.current.packets).accepted}
        self.assertEqual(rows['CNCU2100004'].header.encoding, 'big5')
        # Byte 4 of a CMF2 frame is the encoding tag.
        wrong_encoding[4] = 1
        cases = {
            'length': dict(replacement=self.replacement[:-1]),
            'wrong_digest': dict(digest='0' * 64),
            'range': dict(start=self.start + 1, replacement=self.replacement[1:]),
            'identity': dict(start=self.start - 1, end=self.end - 1, replacement=b'C' + self.replacement[:-1]),
            'encoding': dict(replacement=bytes(wrong_encoding)),
            'crc': dict(replacement=self.replacement[:-1] + bytes([self.replacement[-1] ^ 1])),
            'content': dict(replacement=self.replacement.replace(b'CNCU2100004', b'CNCU2100009')),
        }
        for reason, overrides in cases.items():
            with self.subTest(reason=reason):
                with self.assertRaises((RepairRejected, LookupError, ValueError)):
                    self.repair(**overrides)
        # Nothing was adopted, and the stored receipt still carries its fault.
        self.assertFalse(self.desk.inspection(self.new.manifest)['complete'])
        self.assertEqual(len(self.desk.inspection(self.new.manifest)['faults']), 1)
        self.assertEqual(self.desk.active()['active']['plan']['manifest'], self.old.manifest)

    def test_repeated_repair_is_idempotent_and_conflicting_bytes_are_refused(self):
        first = self.repair()
        again = self.repair()
        self.assertTrue(again['replayed'])
        self.assertTrue(again['adopted'])
        self.assertEqual(again['inspection']['digest'], first['inspection']['digest'])
        self.assertEqual(len(self.desk.inspection(self.new.manifest, effective=True)['repairs']), 1)
        changed = self.replacement[:-1] + bytes([self.replacement[-1] ^ 2])
        with self.assertRaisesRegex(RegistryConflict, 'different replacement'):
            self.repair(replacement=changed)
        self.assertEqual(self.desk.inspection(self.new.manifest, effective=True)['repairs'],
                         first['inspection']['repairs'])

    def test_repair_targets_the_original_receipt_not_its_effective_view(self):
        self.repair()
        effective = self.desk.inspection(self.new.manifest, effective=True)
        self.assertNotEqual(effective['digest'], self.digest)
        with self.assertRaises(LookupError):
            self.repair(digest=effective['digest'])
        self.assertEqual(len(self.desk.inspection(self.new.manifest, effective=True)['repairs']), 1)

    def test_rejected_range_is_not_a_bounded_fault(self):
        report = self.partial['inspection']
        with self.assertRaises(RepairRejected):
            validate(self.new, report, 0, self.start, b'x' * self.start)
        with self.assertRaises(ValueError):
            self.repair(start=0, end=0, replacement=b'')


class TestRepairSlices(unittest.TestCase):
    def setUp(self):
        self.case = rehearsal()
        self.plan = self.case.current.plan
        self.start, self.end = self.case.missing_range()
        self.damaged = self.case.damaged()
        self.replacement = self.case.replacement()
        self.original = inspect(self.plan, [self.damaged]).report()
        row, patch = validate(self.plan, self.original, self.start, self.end, self.replacement)
        self.patch = dict(start=self.start, end=self.end, frame_digest=patch['frame_digest'],
                          replacement_digest=patch['replacement_digest'], evidence=json.dumps(row),
                          terminal=row['terminal'], sequence=row['sequence'], container=row['container'])
        self.effective = patched_report(self.plan, self.original, [self.patch])

    def test_effective_view_matches_one_read_bytewise_and_every_split(self):
        patched = self.damaged[:self.start] + self.replacement + self.damaged[self.end:]
        reference = inspect(self.plan, [patched]).report()
        self.assertEqual([(row['container'], row['range']) for row in reference['accepted']],
                         [(row['container'], row['range']) for row in self.effective['accepted']])
        self.assertTrue(reference['complete'])
        self.assertEqual(inspect(self.plan, (bytes([byte]) for byte in patched)).report(), reference)
        for cut in range(1, len(patched)):
            with self.subTest(cut=cut):
                self.assertEqual(inspect(self.plan, [patched[:cut], patched[cut:]]).report(), reference)

    def test_multibyte_character_split_across_blocks_and_frame_after_gap(self):
        # Q2 carries gb18030 and Q3 big5; split inside a multi-byte sequence.
        patched = self.damaged[:self.start] + self.replacement + self.damaged[self.end:]
        q2 = patched[self.end:]
        cuts = {self.end + q2.index('宁'.encode('gb18030')) + 1, self.start - 1, self.end + 1}
        for cut in sorted(cuts):
            with self.subTest(cut=cut):
                report = inspect(self.plan, [patched[:cut], patched[cut:]]).report()
                self.assertEqual(report, inspect(self.plan, [patched]).report())
                self.assertEqual({row['container'] for row in report['accepted']}, set(self.plan.boxes))

    def test_replacement_frame_in_a_multi_byte_encoding_survives_a_split(self):
        patched = self.damaged[:self.start] + self.replacement + self.damaged[self.end:]
        cut = self.start + self.replacement.index('高'.encode('big5')) + 1
        report = inspect(self.plan, [patched[:cut], patched[cut:]]).report()
        self.assertEqual(report, inspect(self.plan, [patched]).report())
        self.assertEqual(next(row['destination'] for row in report['accepted']
                              if row['container'] == 'CNCU2100004'), '高雄前鎮')

    def test_escape_characters_survive_a_split(self):
        # Q1's destination contains an escaped quote and backslash; cut the
        # blob between the two bytes of the escape sequence.
        patched = self.damaged[:self.start] + self.replacement + self.damaged[self.end:]
        needle = b'\\"'
        cut = patched.index(needle) + 1
        self.assertEqual(inspect(self.plan, [patched[:cut], patched[cut:]]).report(),
                         inspect(self.plan, [patched]).report())


class TestRepairHttp(RepairCase):
    def test_http_repair_route_reports_adoption_and_preserves_original(self):
        query = (f'/repair?manifest={self.new.manifest}&digest={self.digest}'
                 f'&start={self.start}&end={self.end}')
        body = Upload(BytesIO(self.replacement), len(self.replacement))
        result = dispatch(self.desk, 'POST', query, body)
        self.assertTrue(result['adopted'])
        self.assertTrue(result['inspection']['complete'])
        stored = dispatch(self.desk, 'GET', f'/inspection?manifest={self.new.manifest}&digest={self.digest}')
        self.assertFalse(stored['complete'])
        effective = dispatch(self.desk, 'GET',
                             f'/inspection?manifest={self.new.manifest}&digest={self.digest}&effective=1')
        self.assertTrue(effective['complete'])

    def test_http_repair_requires_numeric_offsets_and_bounded_body(self):
        with self.assertRaises(RequestError):
            dispatch(self.desk, 'POST', f'/repair?manifest={self.new.manifest}&digest={self.digest}'
                                        f'&start=x&end={self.end}', Upload(BytesIO(b''), 0))
        with self.assertRaises(RepairRejected):
            dispatch(self.desk, 'POST', f'/repair?manifest={self.new.manifest}&digest={self.digest}'
                                        f'&start={self.start}&end={self.end}',
                     Upload(BytesIO(b'short'), 5))
