"""Operation routes and bounded HTTP upload bodies."""

from http import HTTPStatus
from typing import BinaryIO

from ..wire.service import DEFAULT_READ

PORT = 24721
METADATA_LIMIT = 1024 * 1024
ROUTES = (
    ('GET', '/healthz'), ('GET', '/routes'), ('GET', '/active'), ('GET', '/inspection'), ('GET', '/audit'),
    ('GET', '/policy'),
    ('POST', '/plans'), ('POST', '/submit'), ('POST', '/repair'), ('POST', '/permit'), ('POST', '/verify'),
    ('POST', '/seal'), ('POST', '/reserve'), ('POST', '/redeem'), ('POST', '/policy'),
)
BINARY_ROUTES = frozenset({'/submit', '/repair'})


class RequestError(ValueError):
    def __init__(self, message: str, status: HTTPStatus = HTTPStatus.BAD_REQUEST):
        self.status = status
        super().__init__(message)


class Upload:
    def __init__(self, source: BinaryIO, length: int):
        self.source = source
        self.remaining = length

    def read(self, size: int = DEFAULT_READ) -> bytes:
        if size < 0:
            raise ValueError('request reads must be bounded')
        data = self.source.read(min(size, self.remaining))
        if not data and self.remaining and size:
            raise RequestError('request body ended before Content-Length')
        self.remaining -= len(data)
        return data

    def drain(self) -> bytes:
        """Read the whole bounded body, as required for a binary replacement."""
        parts = []
        while True:
            part = self.read()
            if not part:
                return b''.join(parts)
            parts.append(part)
