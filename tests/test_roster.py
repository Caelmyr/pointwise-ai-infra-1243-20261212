import unittest

from manifestflow.cargo.service import declarations, encode
from manifestflow.roster.contracts import RosterError
from manifestflow.roster.service import AssignmentIndex, changes, load, parse, slot_assignments
from manifestflow.wire.service import scan


class TestRoster(unittest.TestCase):
    def setUp(self):
        self.boxes = ['CNCU0000001', 'CNCU0000002']
        self.document = dict(manifest='M-2', voyage='V2', generation=2, terminals=[
            dict(terminal='Q2', encoding='big5', containers=[self.boxes[1]]),
            dict(terminal='Q1', encoding='utf-8', containers=[self.boxes[0]]),
        ])

    def test_canonical_order_and_fingerprint(self):
        forward = load(self.document)
        backward = load({**self.document, 'terminals': self.document['terminals'][::-1]})
        self.assertEqual(forward, backward)
        self.assertEqual(forward.fingerprint, backward.fingerprint)
        self.assertEqual([slot['terminal'] for slot in slot_assignments(forward)], ['Q1', 'Q2'])
        self.assertNotEqual(forward.fingerprint, load({**self.document, 'generation': 3}).fingerprint)

    def test_duplicate_container_rejected_even_in_distinct_segments(self):
        self.document['terminals'][0]['containers'] = [self.boxes[0]]
        with self.assertRaisesRegex(RosterError, 'unique'):
            load(self.document)

    def test_duplicate_json_member_rejected(self):
        with self.assertRaisesRegex(RosterError, 'duplicate plan field'):
            parse('{"manifest":"A","manifest":"B"}')

    def test_invalid_terminal_and_generation(self):
        with self.assertRaisesRegex(RosterError, 'positive integer'):
            load({**self.document, 'generation': True})
        self.document['terminals'][0]['terminal'] = 'Q0'
        with self.assertRaisesRegex(RosterError, 'Q1 through Q9'):
            load(self.document)

    def test_assignment_requires_voyage_encoding_position_and_identity(self):
        index = AssignmentIndex(load(self.document))
        base = dict(voyage='V2', container=self.boxes[0], destination='east', gross_kg=1)
        cases = [(1, 'utf-8', base, None), (1, 'big5', base, 'terminal_encoding'),
                 (2, 'utf-8', base, 'unassigned_slot'),
                 (1, 'utf-8', {**base, 'voyage': 'V1'}, 'wrong_voyage'),
                 (1, 'utf-8', {**base, 'container': self.boxes[1]}, 'unassigned_container')]
        for sequence, encoding, fields, reason in cases:
            record, = declarations(scan([encode('Q1', sequence, encoding, fields)]))
            self.assertEqual(index.reason(record), reason)
        self.assertEqual(index.missing({('Q1', 1)}), [dict(terminal='Q2', sequence=1, container=self.boxes[1])])

    def test_plan_preview_reports_moved_boxes_and_encoding_changes(self):
        first = load(self.document)
        second = load({**self.document, 'manifest': 'M-3', 'generation': 3, 'terminals': [
            dict(terminal='Q1', encoding='gb18030', containers=[self.boxes[1], 'CNCU0000003']),
        ]})
        diff = changes(first, second)
        self.assertEqual(diff['removed'][0]['container'], self.boxes[0])
        self.assertEqual(diff['reassigned'][0]['previous']['terminal'], 'Q2')
        self.assertEqual(diff['added'][0]['sequence'], 2)
        self.assertEqual(diff['terminal_changes'][0]['next_encoding'], 'gb18030')
        self.assertEqual(diff['terminal_changes'][1]['next_count'], 0)

    def test_terminal_declared_sequence_preserves_non_numeric_container_order(self):
        old = load(self.document)
        self.document['terminals'] = [dict(terminal='Q1', encoding='utf-8', containers=self.boxes[::-1])]
        new = load(self.document)
        assignments = slot_assignments(new)
        self.assertEqual([row['container'] for row in assignments], self.boxes[::-1])
        self.assertEqual([row['sequence'] for row in assignments], [1, 2])
        diff = changes(old, new)
        self.assertEqual(diff['terminal_changes'][0]['incoming_count'], 1)
        self.assertEqual(diff['terminal_changes'][0]['kept_count'], 1)
        self.assertEqual(diff['unchanged'], 0)
