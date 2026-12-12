"""Public frame reader and terminal-side envelope writer."""

from collections.abc import Iterable, Iterator
from typing import BinaryIO
from zlib import crc32

from .contracts import CHECKSUM, CODECS, HEADER, MAGIC, MAX_PAYLOAD, Fault, Frame, Header
from .scanner import Scanner

DEFAULT_READ = 65536


def scan(chunks: Iterable[bytes], origin: int = 0) -> Iterator[Frame | Fault]:
    if type(origin) is not int or origin < 0:
        raise ValueError('origin must be a non-negative byte offset')
    scanner = Scanner(origin)
    for chunk in chunks:
        yield from scanner.push(chunk)
    yield from scanner.finish()


def reads(stream: BinaryIO, size: int = DEFAULT_READ) -> Iterator[bytes]:
    if not 1 <= size <= DEFAULT_READ:
        raise ValueError(f'read size must be between 1 and {DEFAULT_READ}')
    while block := stream.read(size):
        yield block


def pack(terminal: str, sequence: int, encoding: str, payload: bytes) -> bytes:
    codec = next((tag for tag, name in CODECS.items() if name == encoding), None)
    if codec is None:
        raise ValueError(f'unknown encoding: {encoding}')
    if len(terminal) != 2 or type(sequence) is not int or not 1 <= sequence <= 65535:
        raise ValueError('invalid terminal or sequence')
    header = Header(codec, terminal, sequence, len(payload))
    if not header.valid_address or not 0 < header.length <= MAX_PAYLOAD:
        raise ValueError('invalid address or payload length')
    content = HEADER.pack(MAGIC, codec, terminal.encode('ascii'), sequence, header.length) + payload
    return content + CHECKSUM.pack(crc32(content))
