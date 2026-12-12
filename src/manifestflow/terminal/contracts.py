"""Repeatable terminal transmissions for operator rehearsals and diagnostics."""

from dataclasses import dataclass

from ..roster.contracts import Plan


@dataclass(frozen=True, slots=True)
class Transmission:
    plan: Plan
    packets: tuple[bytes, ...]

    def blob(self) -> bytes:
        return b''.join(self.packets)

    def packet_ranges(self) -> list[list[int]]:
        origin = 0
        spans = []
        for packet in self.packets:
            end = origin + len(packet)
            spans.append([origin, end])
            origin = end
        return spans


@dataclass(frozen=True, slots=True)
class Rehearsal:
    previous: Transmission
    current: Transmission
    damaged_index: int

    def missing_range(self) -> tuple[int, int]:
        index = self.damaged_index
        start = sum(len(packet) for packet in self.current.packets[:index])
        return start, start + len(self.current.packets[index])

    def damaged(self) -> bytes:
        data = bytearray(self.current.blob())
        _, end = self.missing_range()
        data[end - 1] ^= 1
        return bytes(data)

    def replacement(self) -> bytes:
        return self.current.packets[self.damaged_index]


@dataclass(frozen=True, slots=True)
class BenchResult:
    records: int
    size: int
    accepted: int
    durations: tuple[float, ...]
    traced_peak: int

    def document(self) -> dict:
        import math

        elapsed = sorted(self.durations)
        return dict(records=self.records, bytes=self.size, accepted=self.accepted, runs=len(elapsed),
                    throughput_records_per_second=round(self.records * len(elapsed) / sum(elapsed), 2),
                    p95_ms=round(elapsed[math.ceil(len(elapsed) * .95) - 1] * 1000, 3),
                    peak_bytes=self.traced_peak)
