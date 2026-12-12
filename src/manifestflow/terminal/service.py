"""Operator fixtures, throughput rehearsal and partition replay."""

from pathlib import Path
from random import Random
from time import perf_counter
import json
import tracemalloc

from ..intake.service import inspect
from .contracts import BenchResult
from .traffic import order_variant, scheduled, split
from .traffic import rehearsal as rehearsal


def export_sample(directory: Path) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    case = rehearsal()
    inputs = {
        'old-plan.json': json.dumps(case.previous.plan.document(), ensure_ascii=False, indent=2).encode('utf-8') + b'\n',
        'next-plan.json': json.dumps(case.current.plan.document(), ensure_ascii=False, indent=2).encode('utf-8') + b'\n',
        'previous.cmf': case.previous.blob(), 'complete.cmf': case.current.blob(),
        'damaged.cmf': case.damaged(), 'q3-repair.cmf': case.replacement(),
    }
    # An existing operator's inputs should never be silently overwritten.
    files = {name: directory / name for name in inputs}
    if any(path.exists() for path in files.values()):
        raise FileExistsError('sample files already exist in destination')
    created = []
    try:
        for name, payload in inputs.items():
            with files[name].open('xb') as target:
                created.append(files[name])
                target.write(payload)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return dict(files={name: str(path) for name, path in files.items()}, fault_range=list(case.missing_range()),
                packet_ranges=case.current.packet_ranges())


def bench(records: int, runs: int, read_size: int) -> dict:
    if not 1 <= runs <= 40 or not 1 <= read_size <= 65536:
        raise ValueError('runs must be 1..40 and read size must be 1..65536')
    batch = scheduled(records)
    blob = batch.blob()

    def run():
        return inspect(batch.plan, (blob[start:start + read_size] for start in range(0, len(blob), read_size)))

    elapsed = []
    for _ in range(runs):
        start = perf_counter()
        report = run()
        elapsed.append(perf_counter() - start)
    already_traced = tracemalloc.is_tracing()
    if not already_traced:
        tracemalloc.start()
    try:
        run()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        if not already_traced:
            tracemalloc.stop()
    return BenchResult(records, len(blob), len(report.accepted), tuple(elapsed), peak).document()


def fuzz(seed: int, rounds: int) -> dict:
    if not 1 <= rounds <= 2000:
        raise ValueError('rounds must be 1..2000')
    rng = Random(seed)
    case = rehearsal()
    for round_index in range(rounds):
        first = case.current.blob() if round_index % 2 else case.damaged()
        blob = first if round_index % 3 else first + case.current.packets[0]
        reference = inspect(case.current.plan, (blob,)).report()
        observed = inspect(case.current.plan, split(blob, rng, 47)).report()
        if reference != observed:
            fields = sorted(key for key in reference if reference[key] != observed[key])
            return dict(equal=False, seed=seed, round=round_index, differing_fields=fields)
    expected = inspect(case.current.plan, case.current.packets)
    expected_boxes = [(item.cargo, item.digest) for item in expected.accepted]
    for index in range(min(rounds, 32)):
        shuffled = order_variant(case.current, rng)
        actual = inspect(case.current.plan, split(shuffled, rng, 47))
        if not actual.complete or [(row.cargo, row.digest) for row in actual.accepted] != expected_boxes:
            return dict(equal=False, seed=seed, round=index, differing_fields=['accepted'])
    return dict(equal=True, seed=seed, rounds=rounds,
                reorder_rounds=min(rounds, 32), modes=['complete', 'bad_crc', 'identical_resend', 'terminal_reorder'])
