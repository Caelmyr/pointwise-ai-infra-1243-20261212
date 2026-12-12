"""Incremental scanner. The cursor advances within each read before compacting."""

from hashlib import sha256
from zlib import crc32

from .contracts import CHECKSUM, HEADER, MAGIC, MAX_PAYLOAD, Fault, Frame, Header, Span


class Scanner:
    def __init__(self, origin: int):
        self.offset = origin
        self.pending = bytearray()
        self.junk_start: int | None = None
        self.finished = False

    def _flush_junk(self, boundary: int, events: list[Frame | Fault]) -> None:
        if self.junk_start is not None:
            events.append(Fault('unframed_bytes', Span(self.junk_start, boundary)))
            self.junk_start = None

    def push(self, chunk: bytes) -> list[Frame | Fault]:
        if self.finished:
            raise ValueError('stream already ended')
        self.pending.extend(chunk)
        buf = self.pending
        cursor = 0
        events: list[Frame | Fault] = []
        while cursor < len(buf):
            start = buf.find(MAGIC, cursor)
            if start < 0:
                # Retain enough bytes for a magic token split across reads.
                advance = max(cursor, len(buf) - len(MAGIC) + 1)
                if advance > cursor and self.junk_start is None:
                    self.junk_start = self.offset + cursor
                cursor = advance
                break
            if start > cursor and self.junk_start is None:
                self.junk_start = self.offset + cursor
            self._flush_junk(self.offset + start, events)
            cursor = start
            if len(buf) - start < HEADER.size:
                break
            header = Header.unpack(buf, start)
            if not 0 < header.length <= MAX_PAYLOAD:
                events.append(Fault('payload_length', Span(self.offset + start, self.offset + start + HEADER.size), header))
                cursor += HEADER.size
                continue
            stop = start + header.frame_length
            if stop > len(buf):
                break
            span = Span(self.offset + start, self.offset + stop)
            checked = stop - CHECKSUM.size
            content = bytes(buf[start:checked])
            if crc32(content) != CHECKSUM.unpack_from(buf, checked)[0]:
                events.append(Fault('crc', span, header))
            elif not header.valid_address:
                events.append(Fault('terminal_address', span, header))
            elif header.encoding is None:
                events.append(Fault('unknown_encoding', span, header))
            else:
                events.append(Frame(header, span, content[HEADER.size:], sha256(content).hexdigest()))
            cursor = stop
        del buf[:cursor]
        self.offset += cursor
        return events

    def finish(self) -> list[Fault]:
        if self.finished:
            return []
        self.finished = True
        events: list[Fault] = []
        boundary = self.offset + len(self.pending)
        if self.pending.startswith(MAGIC):
            self._flush_junk(self.offset, events)
            header = Header.unpack(self.pending, 0) if len(self.pending) >= HEADER.size else None
            events.append(Fault('truncated_frame', Span(self.offset, boundary), header))
        elif self.pending and self.junk_start is None:
            self.junk_start = self.offset
        self._flush_junk(boundary, events)
        self.pending.clear()
        self.offset = boundary
        return events
