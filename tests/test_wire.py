import io
import unittest

from manifestflow.wire.contracts import HEADER, MAGIC, MAX_PAYLOAD, Fault, Frame
from manifestflow.wire.service import pack, reads, scan


class TestWire(unittest.TestCase):
    def test_split_every_boundary(self):
        payloads = ('洋"山\\'.encode(), '宁波'.encode('gb18030'), '前鎮'.encode('big5'))
        frames = [pack(f'Q{i}', 1, codec, data) for i, (codec, data) in enumerate(
            zip(('utf-8', 'gb18030', 'big5'), payloads), 1)]
        blob = b''.join(frames)
        expected = list(scan([blob]))
        self.assertEqual([row.payload for row in expected], list(payloads))
        self.assertEqual([row.span.end for row in expected], [len(frames[0]), len(blob) - len(frames[-1]), len(blob)])
        for split in range(1, len(blob)):
            self.assertEqual(list(scan([blob[:split], b'', blob[split:]])), expected)
        self.assertEqual(list(scan([bytes([byte]) for byte in blob])), expected)

    def test_crc_fault_leaves_next_frame_aligned(self):
        first = pack('Q3', 1, 'big5', '高雄CMF2'.encode('big5'))
        broken = first[:-1] + bytes([first[-1] ^ 1])
        later = pack('Q2', 1, 'gb18030', b'continued')
        events = list(scan([broken + later], origin=103))
        self.assertEqual(len(events), 2)
        self.assertIsInstance(events[0], Fault)
        self.assertTrue(events[0].is_bounded_crc_failure)
        self.assertEqual(events[0].span.pair(), [103, 103 + len(first)])
        self.assertIsInstance(events[1], Frame)
        self.assertEqual(events[1].span.start, 103 + len(first))

    def test_recover_after_oversized_header_and_junk(self):
        invalid = HEADER.pack(MAGIC, 1, b'Q1', 1, MAX_PAYLOAD + 1)
        good = pack('Q1', 1, 'utf-8', b'ok')
        blob = b'xCM' + invalid + b'XX' + good + b'...'
        expected = list(scan([blob]))
        self.assertEqual([e.reason if isinstance(e, Fault) else 'good' for e in expected],
                         ['unframed_bytes', 'payload_length', 'unframed_bytes', 'good', 'unframed_bytes'])
        self.assertEqual([e.span.start for e in expected], [0, 3, 3 + HEADER.size, 5 + HEADER.size, len(blob) - 3])
        for size in range(1, 15):
            self.assertEqual(list(scan(reads(io.BytesIO(blob), size))), expected)

    def test_truncated_tail_never_yields_data(self):
        good = pack('Q1', 1, 'utf-8', '上海'.encode())
        for length in (4, HEADER.size - 1, HEADER.size + 1, len(good) - 1):
            events = list(scan([good[:2], good[2:length]]))
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].reason, 'truncated_frame')
            self.assertEqual(events[0].span.pair(), [0, length])

    def test_no_magic_run_has_one_absolute_fault(self):
        data = b'junk' * 4096
        events = list(scan(reads(io.BytesIO(data), 29), 9))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].span.pair(), [9, len(data) + 9])

    def test_writer_and_reader_bounds(self):
        for terminal, seq, encoding, data in [('Q0', 1, 'utf-8', b'a'), ('Q1', 0, 'utf-8', b'a'),
                                               ('Q1', 1, 'ascii', b'a'), ('Q2', 1, 'big5', b'')]:
            with self.assertRaises(ValueError):
                pack(terminal, seq, encoding, data)
        with self.assertRaises(ValueError):
            list(reads(io.BytesIO(b'abc'), 0))
        with self.assertRaises(ValueError):
            list(scan([], -1))

    def test_exact_payload_limit_retains_following_frame_after_read_tail(self):
        first = pack('Q1', 65535, 'utf-8', b'x' * MAX_PAYLOAD)
        second = pack('Q3', 1, 'big5', b'last')
        blob = first + second
        events = list(scan(reads(io.BytesIO(blob), 197), origin=370))
        self.assertEqual([row.payload for row in events], [b'x' * MAX_PAYLOAD, b'last'])
        self.assertEqual(events[1].span.pair(), [370 + len(first), 370 + len(blob)])
        self.assertEqual(events[0].header.sequence, 65535)

    def test_valid_crc_with_unknown_encoding_only_quarantines_one_frame(self):
        from zlib import crc32
        from manifestflow.wire.contracts import CHECKSUM
        unknown = HEADER.pack(MAGIC, 9, b'Q1', 1, 1) + b'a'
        unknown += CHECKSUM.pack(crc32(unknown))
        valid = pack('Q1', 2, 'utf-8', b'b')
        events = list(scan([unknown + valid[:2], valid[2:]]))
        self.assertEqual(events[0].reason, 'unknown_encoding')
        self.assertEqual(events[0].span.end, events[1].span.start)
        self.assertEqual(events[1].header.sequence, 2)
