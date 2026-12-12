"""Assemble scheduled traffic in terminal encoding, with configurable order."""

from collections import defaultdict
from collections.abc import Iterator
from random import Random

from ..cargo.service import encode
from ..roster.contracts import MAX_BOXES
from ..roster.service import load
from .contracts import Rehearsal, Transmission

TERMINALS = ('Q1', 'Q2', 'Q3')
ENCODINGS = ('utf-8', 'gb18030', 'big5')
PORTS = ('上海洋山 "东"\\A', '宁波北仑', '高雄前鎮')


def compose(manifest: str, voyage: str, generation: int, rows: list[tuple[str, str, str]]) -> Transmission:
    groups: defaultdict[str, list[str]] = defaultdict(list)
    packets = []
    encoding_by_terminal = dict(zip(TERMINALS, ENCODINGS))
    for terminal, container, destination in rows:
        groups[terminal].append(container)
        cargo = dict(voyage=voyage, container=container, destination=destination, gross_kg=18000)
        packets.append(encode(terminal, len(groups[terminal]), encoding_by_terminal[terminal], cargo))
    document = dict(manifest=manifest, voyage=voyage, generation=generation,
                    terminals=[dict(terminal=terminal, encoding=encoding_by_terminal[terminal], containers=boxes)
                               for terminal, boxes in groups.items()])
    return Transmission(load(document), tuple(packets))


def rehearsal() -> Rehearsal:
    previous = compose('MFT-SHA-777', 'V777', 777, [('Q1', 'CNCU2000000', '上海洋山')])
    current = compose('MFT-SHA-778', 'V778', 778, [
        ('Q1', 'CNCU2100001', PORTS[0]), ('Q1', 'CNCU2100002', '苏州工业园'),
        ('Q3', 'CNCU2100004', PORTS[2]), ('Q2', 'CNCU2100003', PORTS[1]),
    ])
    return Rehearsal(previous, current, 2)


def scheduled(count: int) -> Transmission:
    if not 1 <= count <= MAX_BOXES:
        raise ValueError(f'records must be between 1 and {MAX_BOXES}')
    rows = [(TERMINALS[i % 3], f'CNCU{i:07d}', PORTS[i % 3]) for i in range(count)]
    return compose('MFT-BENCH', 'V-BENCH', 1, rows)


def split(blob: bytes, rng: Random, maximum: int) -> Iterator[bytes]:
    if maximum < 1:
        raise ValueError('maximum split size must be positive')
    offset = 0
    while offset < len(blob):
        size = rng.randint(1, maximum)
        yield blob[offset:offset + size]
        offset += size


def order_variant(transmission: Transmission, rng: Random) -> bytes:
    """Send sealed envelopes in a new transport order, keeping terminal sequence IDs."""
    packets = list(transmission.packets)
    rng.shuffle(packets)
    return b''.join(packets)
