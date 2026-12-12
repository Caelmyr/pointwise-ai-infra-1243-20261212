"""Byte-level CMF2 envelope and inspection records."""

from dataclasses import dataclass
from struct import Struct

MAGIC = b'CMF2'
HEADER = Struct('>4sB2sHI')
CHECKSUM = Struct('>I')
MAX_PAYLOAD = 4096
CODECS = {1: 'utf-8', 2: 'gb18030', 3: 'big5'}


@dataclass(frozen=True, slots=True)
class Span:
    start: int
    end: int

    def pair(self) -> list[int]:
        return [self.start, self.end]


@dataclass(frozen=True, slots=True)
class Header:
    codec: int
    terminal: str
    sequence: int
    length: int

    @classmethod
    def unpack(cls, source: bytearray, offset: int) -> 'Header':
        _, codec, terminal, sequence, length = HEADER.unpack_from(source, offset)
        return cls(codec, terminal.decode('ascii', errors='replace'), sequence, length)

    @property
    def encoding(self) -> str | None:
        return CODECS.get(self.codec)

    @property
    def frame_length(self) -> int:
        return HEADER.size + self.length + CHECKSUM.size

    @property
    def valid_address(self) -> bool:
        return (len(self.terminal) == 2 and self.terminal[0] == 'Q'
                and '1' <= self.terminal[1] <= '9' and self.sequence > 0)


@dataclass(frozen=True, slots=True)
class Frame:
    header: Header
    span: Span
    payload: bytes
    digest: str


@dataclass(frozen=True, slots=True)
class Fault:
    reason: str
    span: Span
    header: Header | None = None

    def report(self) -> dict:
        result = {'reason': self.reason, 'range': self.span.pair()}
        if self.header is not None:
            result.update(terminal=self.header.terminal, sequence=self.header.sequence,
                          encoding=self.header.encoding)
        if self.reason == 'crc':
            result['bounded_frame'] = self.is_bounded_crc_failure
        return result

    @property
    def is_bounded_crc_failure(self) -> bool:
        header = self.header
        if self.reason != 'crc' or header is None:
            return False
        return (header.valid_address and header.encoding is not None and 0 < header.length <= MAX_PAYLOAD
                and self.span.end - self.span.start == header.frame_length)
