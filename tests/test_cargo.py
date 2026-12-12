import unittest

from manifestflow.cargo.contracts import Evidence, InvalidCargo
from manifestflow.cargo.service import declarations, encode, interpret, summary
from manifestflow.wire.service import pack, scan


class TestCargo(unittest.TestCase):
    def payload(self, destination='上海「港」\\东', weight=18000):
        return dict(voyage='V1', container='CNCU0000001', destination=destination, gross_kg=weight)

    def test_codec_specific_unicode_and_escape(self):
        fields = ['上海"港"\\东', '宁波"𠀀"\\东', '高雄"前鎮"\\港']
        for index, encoding in enumerate(('utf-8', 'gb18030', 'big5'), 1):
            packet = encode(f'Q{index}', index, encoding, self.payload(fields[index - 1]))
            row, = declarations(scan(bytes([byte]) for byte in packet))
            self.assertIsInstance(row, Evidence)
            self.assertEqual(row.cargo.destination, fields[index - 1])
            self.assertEqual(row.span.pair(), [0, len(packet)])

    def test_bad_encoded_text_stays_a_local_fault(self):
        invalid = pack('Q1', 1, 'utf-8', b'{"broken":"\xff"}')
        valid = encode('Q2', 1, 'gb18030', self.payload('宁波'))
        fault, row = declarations(scan([invalid + valid], 21))
        self.assertEqual(fault.reason, 'invalid_encoded_text')
        self.assertEqual(fault.span.start, 21)
        self.assertEqual(row.span.start, 21 + len(invalid))

    def test_duplicate_keys_and_non_finite_elicit_distinct_faults(self):
        for raw, reason in [(b'{"container":"A","container":"B"}', 'duplicate_field'),
                            (b'{"gross_kg":NaN}', 'non_finite_number')]:
            with self.subTest(reason=reason):
                frame, = scan([pack('Q1', 1, 'utf-8', raw)])
                self.assertEqual(interpret(frame).reason, reason)

    def test_schema_requires_exact_fields_and_finite_integer_weight(self):
        for weight in (False, 1.25, 0, 70001):
            with self.assertRaisesRegex(InvalidCargo, 'weight_field'):
                encode('Q1', 1, 'utf-8', self.payload(weight=weight))
        with self.assertRaisesRegex(InvalidCargo, 'declaration_fields'):
            encode('Q1', 1, 'utf-8', {**self.payload(), 'source': 'dock'})

    def test_destination_preserves_controls_used_by_json_but_rejects_surrogates(self):
        fields = self.payload('east\twing\n2')
        row, = declarations(scan([encode('Q1', 1, 'utf-8', fields)]))
        self.assertEqual(row.cargo.destination, fields['destination'])
        with self.assertRaisesRegex(InvalidCargo, 'destination_field'):
            encode('Q1', 1, 'utf-8', self.payload('bad\udc00'))
        with self.assertRaisesRegex(InvalidCargo, 'unrepresentable_destination'):
            encode('Q3', 1, 'big5', self.payload('🚢'))

    def test_summary_retains_source_and_groups_equivalent_display_labels(self):
        first = encode('Q1', 1, 'utf-8', self.payload('Ｅast  Dock', 1))
        second = encode('Q2', 2, 'gb18030', self.payload('East\tDock', 70000))
        entries = list(declarations(scan([first, second])))
        totals = summary(entries)
        self.assertEqual(entries[0].cargo.destination, 'Ｅast  Dock')
        self.assertEqual(totals['gross_kg'], 70001)
        self.assertEqual(totals['destinations'], [{'destination': 'East Dock', 'container_count': 2, 'gross_kg': 70001}])
        self.assertEqual(totals['lightest_kg'], 1)
        self.assertEqual(totals['heaviest_kg'], 70000)

    def test_bad_json_does_not_hide_next_crc_valid_declaration(self):
        frame1 = pack('Q1', 1, 'utf-8', b'{"voyage":')
        frame2 = encode('Q1', 2, 'utf-8', self.payload('Paris'))
        report = list(declarations(scan([frame1 + frame2])))
        self.assertEqual(report[0].reason, 'invalid_json')
        self.assertEqual(report[0].span.end, report[1].span.start)
        self.assertEqual(report[1].cargo.container, 'CNCU0000001')

    def test_zero_cargo_has_empty_summary_without_fabricated_measurement(self):
        empty = summary([])
        self.assertIsNone(empty['lightest_kg'])
        self.assertIsNone(empty['heaviest_kg'])
        self.assertEqual(empty['voyages'], {})
        self.assertEqual(empty['containers'], 0)
        self.assertEqual(empty['gross_kg'], 0)
