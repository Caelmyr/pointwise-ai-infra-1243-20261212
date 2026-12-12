"""Registered terminal assignments for one immutable manifest generation."""

from dataclasses import dataclass
from hashlib import sha256
import json
import re

MANIFEST = re.compile(r'[A-Z0-9][A-Z0-9-]{0,39}')
TERMINAL = re.compile(r'Q[1-9]')
MAX_GENERATION = (1 << 63) - 1
MAX_BOXES = 20_000


def compact_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


@dataclass(frozen=True, slots=True)
class Terminal:
    name: str
    encoding: str
    boxes: tuple[str, ...]

    def document(self) -> dict:
        return {'terminal': self.name, 'encoding': self.encoding, 'containers': list(self.boxes)}


@dataclass(frozen=True, slots=True)
class Plan:
    manifest: str
    voyage: str
    generation: int
    terminals: tuple[Terminal, ...]

    def document(self) -> dict:
        return dict(manifest=self.manifest, voyage=self.voyage, generation=self.generation,
                    terminals=[terminal.document() for terminal in self.terminals])

    @property
    def fingerprint(self) -> str:
        return sha256(compact_json(self.document()).encode('utf-8')).hexdigest()

    @property
    def boxes(self) -> frozenset[str]:
        return frozenset(box for terminal in self.terminals for box in terminal.boxes)

    def slots(self) -> dict[tuple[str, int], str]:
        return {(terminal.name, seq): box for terminal in self.terminals
                for seq, box in enumerate(terminal.boxes, 1)}


class RosterError(ValueError):
    """An invalid or contradictory dispatch plan."""


@dataclass(frozen=True, slots=True)
class Position:
    terminal: str
    sequence: int
    encoding: str

    def document(self) -> dict:
        return dict(terminal=self.terminal, sequence=self.sequence, encoding=self.encoding)


@dataclass(frozen=True, slots=True)
class Reassignment:
    container: str
    previous: Position
    next: Position

    def document(self) -> dict:
        return dict(container=self.container, previous=self.previous.document(), next=self.next.document())
