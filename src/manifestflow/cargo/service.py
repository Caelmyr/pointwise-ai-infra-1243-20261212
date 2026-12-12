"""Link decoded declarations and rejects to their original byte evidence."""

from collections.abc import Iterable, Iterator
import json

from ..wire.contracts import CODECS, Fault, Frame
from ..wire.service import pack
from .contracts import Cargo, DestinationTotal, Evidence, InvalidCargo
from .interpret import decode, destination_label, verify


def interpret(frame: Frame) -> Evidence | Fault:
    encoding = frame.header.encoding
    if encoding is None:
        return Fault('unknown_encoding', frame.span, frame.header)
    try:
        cargo = decode(frame.payload, encoding)
    except InvalidCargo as exc:
        return Fault(exc.reason, frame.span, frame.header)
    return Evidence(cargo, frame.header, frame.span, frame.digest)


def declarations(events: Iterable[Frame | Fault]) -> Iterator[Evidence | Fault]:
    for event in events:
        yield event if isinstance(event, Fault) else interpret(event)


def encode(terminal: str, sequence: int, encoding: str, fields: Cargo | dict) -> bytes:
    if encoding not in CODECS.values():
        raise InvalidCargo('unknown_encoding')
    cargo = verify(fields.fields() if isinstance(fields, Cargo) else fields)
    text = json.dumps(cargo.fields(), ensure_ascii=False, separators=(',', ':'))
    try:
        payload = text.encode(encoding)
    except UnicodeEncodeError as exc:
        raise InvalidCargo('unrepresentable_destination') from exc
    return pack(terminal, sequence, encoding, payload)


class CargoSummary:
    """Accepted weight and destination counts for the receiving desk."""

    def __init__(self):
        self.by_destination: dict[str, DestinationTotal] = {}
        self.by_encoding: dict[str, int] = {}
        self.by_terminal: dict[str, DestinationTotal] = {}
        self.lightest_kg: int | None = None
        self.heaviest_kg: int | None = None
        self.total_kg = 0
        self.count = 0
        self.boxes_by_voyage: dict[str, int] = {}

    def include(self, row: Evidence) -> None:
        label = destination_label(row.cargo.destination)
        if label not in self.by_destination:
            self.by_destination[label] = DestinationTotal()
        self.by_destination[label].include(row.cargo)
        encoding = row.header.encoding
        if encoding is None:
            raise InvalidCargo('unknown_encoding')
        self.by_encoding[encoding] = self.by_encoding.get(encoding, 0) + 1
        terminal = row.header.terminal
        if terminal not in self.by_terminal:
            self.by_terminal[terminal] = DestinationTotal()
        self.by_terminal[terminal].include(row.cargo)
        weight = row.cargo.gross_kg
        if self.lightest_kg is None or weight < self.lightest_kg:
            self.lightest_kg = weight
        if self.heaviest_kg is None or weight > self.heaviest_kg:
            self.heaviest_kg = weight
        self.total_kg += weight
        self.count += 1
        voyage = row.cargo.voyage
        self.boxes_by_voyage[voyage] = self.boxes_by_voyage.get(voyage, 0) + 1

    def document(self) -> dict:
        return dict(containers=self.count, gross_kg=self.total_kg,
                    by_encoding=dict(sorted(self.by_encoding.items())),
                    lightest_kg=self.lightest_kg, heaviest_kg=self.heaviest_kg,
                    voyages=dict(sorted(self.boxes_by_voyage.items())),
                    terminals=[dict(terminal=name, container_count=group.container_count, gross_kg=group.gross_kg)
                               for name, group in sorted(self.by_terminal.items())],
                    destinations=[group.document(label) for label, group in sorted(self.by_destination.items())])


def summary(rows: Iterable[Evidence]) -> dict:
    totals = CargoSummary()
    for row in rows:
        totals.include(row)
    return totals.document()
