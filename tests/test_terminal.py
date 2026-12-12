from pathlib import Path
from random import Random
import tempfile
import unittest

from manifestflow.intake.service import inspect
from manifestflow.roster.service import parse
from manifestflow.terminal.service import bench, export_sample, fuzz
from manifestflow.terminal.traffic import order_variant, rehearsal, scheduled, split


class TestTerminal(unittest.TestCase):
    def test_fixture_replacement_covers_exact_range(self):
        case = rehearsal()
        start, end = case.missing_range()
        damaged = case.damaged()
        self.assertEqual(damaged[:start] + case.replacement() + damaged[end:], case.current.blob())
        self.assertNotEqual(damaged[start:end], case.replacement())
        self.assertEqual(case.current.packet_ranges()[case.damaged_index], [start, end])

    def test_export_files_are_interoperable_and_do_not_clobber(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            exported = export_sample(path)
            with self.assertRaises(FileExistsError):
                export_sample(path)
            plan = parse((path / 'next-plan.json').read_text(encoding='utf-8'))
            data = (path / 'damaged.cmf').read_bytes()
            inspection = inspect(plan, [data]).report()
            self.assertEqual(inspection['faults'][0]['range'], exported['fault_range'])

    def test_repeatable_partitions_reconstruct_payload(self):
        blob = rehearsal().current.blob()
        a = list(split(blob, Random(987), 7))
        b = list(split(blob, Random(987), 7))
        self.assertEqual(a, b)
        self.assertEqual(b''.join(a), blob)
        self.assertTrue(all(1 <= len(chunk) <= 7 for chunk in a))

    def test_mixed_reorder_respects_declared_terminal_sequence(self):
        transmission = scheduled(7)
        shuffled = order_variant(transmission, Random(42))
        self.assertNotEqual(shuffled, transmission.blob())
        data = inspect(transmission.plan, [shuffled])
        self.assertTrue(data.complete)
        self.assertEqual(len(data.accepted), 7)
        self.assertEqual(len(data.cargo_totals['by_encoding']), 3)

    def test_benchmark_measures_real_ingest_and_validates_scale(self):
        metrics = bench(17, 2, 83)
        self.assertEqual(metrics['accepted'], 17)
        self.assertEqual(metrics['runs'], 2)
        self.assertGreater(metrics['throughput_records_per_second'], 0)
        self.assertGreater(metrics['peak_bytes'], 0)
        with self.assertRaises(ValueError):
            bench(0, 2, 83)

    def test_fuzz_is_seeded_and_exercises_bad_and_replay_modes(self):
        a = fuzz(55, 8)
        self.assertEqual(a, fuzz(55, 8))
        self.assertTrue(a['equal'])
        self.assertIn('bad_crc', a['modes'])
        self.assertEqual(a['reorder_rounds'], 8)

    def test_generation_covers_final_uneven_group(self):
        batch = scheduled(8)
        self.assertEqual([len(terminal.boxes) for terminal in batch.plan.terminals], [3, 3, 2])
        result = inspect(batch.plan, [batch.blob()])
        report = result.report()
        self.assertEqual(report['cargo_totals']['gross_kg'], 8 * 18000)
        self.assertEqual(report['receiver_notes']['inspection_bytes']['verified'], len(batch.blob()))
        self.assertIn('CNCU0000007', batch.plan.boxes)

    def test_fuzz_and_bench_reject_out_of_budget_arguments(self):
        with self.assertRaisesRegex(ValueError, 'rounds'):
            fuzz(0, 2001)
        with self.assertRaisesRegex(ValueError, 'read size'):
            bench(4, 2, 65537)
        with self.assertRaisesRegex(ValueError, 'split size'):
            list(split(b'a', Random(1), 0))
