"""Container declaration and content-validated evidence."""

from dataclasses import dataclass
import re

from ..wire.contracts import Header, Span

CONTAINER = re.compile(r'[A-Z]{4}[0-9]{7}')
VOYAGE = re.compile(r'[A-Z0-9][A-Z0-9-]{0,23}')
REQUIRED_FIELDS = frozenset({'voyage', 'container', 'destination', 'gross_kg'})
MAX_GROSS_KG = 70_000
MAX_DESTINATION = 140


@dataclass(frozen=True, slots=True)
class Cargo:
    voyage: str
    container: str
    destination: str
    gross_kg: int

    def fields(self) -> dict:
        return dict(voyage=self.voyage, container=self.container,
                    destination=self.destination, gross_kg=self.gross_kg)


@dataclass(frozen=True, slots=True)
class Evidence:
    cargo: Cargo
    header: Header
    span: Span
    digest: str

    def report(self) -> dict:
        return {**self.cargo.fields(), 'terminal': self.header.terminal,
                'sequence': self.header.sequence, 'encoding': self.header.encoding,
                'range': self.span.pair(), 'digest': self.digest}


class InvalidCargo(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(slots=True)
class DestinationTotal:
    container_count: int = 0
    gross_kg: int = 0

    def include(self, cargo: Cargo) -> None:
        self.container_count += 1
        self.gross_kg += cargo.gross_kg

    def document(self, destination: str) -> dict:
        return dict(destination=destination, container_count=self.container_count, gross_kg=self.gross_kg)
