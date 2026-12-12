"""Small HTTP adapter for the receiving desk. Uploads stream into the parser."""

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from urllib.parse import parse_qs, urlsplit

from ..intake.contracts import MAX_UPLOAD
from ..intake.repair import RepairRejected
from ..registry.contracts import PolicyError, RegistryConflict, UnknownAttempt, UnknownManifest
from ..roster.service import parse
from ..wire.service import reads
from .contracts import BINARY_ROUTES, METADATA_LIMIT, ROUTES, RequestError, Upload
from .service import Desk


def values(query: dict, required: set[str], optional: set[str] = frozenset()) -> dict:
    if not required <= query.keys() <= required | optional or any(len(items) != 1 or not items[0] for items in query.values()):
        raise RequestError(f'expected query fields: {sorted(required)}')
    return {key: items[0] for key, items in query.items()}


def json_object(body: Upload, keys: set[str]) -> dict:
    result = json.loads(body.read(METADATA_LIMIT).decode('utf-8'))
    if not isinstance(result, dict) or result.keys() != keys or any(not isinstance(value, str) for value in result.values()):
        raise RequestError(f'expected string fields: {sorted(keys)}')
    return result


def repair_parameters(query: dict) -> dict:
    fields = values(query, {'manifest', 'digest'}, {'start', 'end'})
    for name in ('start', 'end'):
        if name not in fields or not fields[name].isascii() or not fields[name].isdigit():
            raise RequestError('repair requires non-negative start and end offsets')
    return dict(manifest=fields['manifest'], digest=fields['digest'],
                start=int(fields['start']), end=int(fields['end']))


def dispatch(desk: Desk, method: str, target: str, body: Upload | None = None) -> dict:
    url = urlsplit(target)
    query = parse_qs(url.query, keep_blank_values=True, max_num_fields=8)
    route = method, url.path
    if route not in ROUTES:
        raise RequestError('route not found', HTTPStatus.NOT_FOUND)
    if route == ('GET', '/healthz'):
        return dict(status='ok')
    if route == ('GET', '/routes'):
        return dict(routes=[f'{verb} {path}' for verb, path in ROUTES])
    if route == ('GET', '/active'):
        return desk.active()
    if route == ('GET', '/policy'):
        return desk.policy()
    if route == ('GET', '/inspection'):
        parameters = values(query, {'manifest'}, {'digest', 'effective'})
        if 'effective' in parameters:
            if parameters.pop('effective') != '1':
                raise RequestError('effective must be 1 when present')
            parameters['effective'] = True
        return desk.inspection(**parameters)
    if route == ('GET', '/audit'):
        return desk.audit(**values(query, {'manifest'}))
    if body is None:
        raise RequestError('missing request body')
    if route == ('POST', '/plans'):
        return desk.add(parse(body.read(METADATA_LIMIT).decode('utf-8')))
    if route == ('POST', '/submit'):
        return desk.submit(**values(query, {'manifest'}), chunks=reads(body))
    if route == ('POST', '/repair'):
        parameters = repair_parameters(query)
        return desk.repair(replacement=body.drain(), **parameters)
    if route == ('POST', '/policy'):
        return desk.set_policy(**json_object(body, {'policy'}))
    if route == ('POST', '/permit'):
        return desk.permit(**json_object(body, {'voyage', 'manifest', 'container'}))
    if route == ('POST', '/reserve'):
        return desk.reserve(**json_object(body, {'permit_id', 'voyage', 'manifest', 'container'}))
    if route == ('POST', '/redeem'):
        return desk.redeem(**json_object(body, {'appointment_id', 'voyage', 'manifest', 'container'}))
    if route == ('POST', '/verify'):
        return desk.verify(**json_object(body, {'permit_id', 'voyage', 'manifest', 'container'}))
    return desk.seal(**json_object(body, {'voyage', 'manifest'}))


class DeskHandler(BaseHTTPRequestHandler):
    desk: Desk

    def _body(self) -> Upload:
        lengths = self.headers.get_all('Content-Length') or []
        if self.headers.get('Transfer-Encoding') or len(lengths) != 1:
            raise RequestError('exactly one Content-Length is required')
        if not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 10:
            raise RequestError('invalid Content-Length')
        limit = MAX_UPLOAD if urlsplit(self.path).path in BINARY_ROUTES else METADATA_LIMIT
        length = int(lengths[0])
        if length > limit:
            raise RequestError('request too large', HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        return Upload(self.rfile, length)

    def _handle(self, method: str) -> None:
        try:
            output = dispatch(self.desk, method, self.path, self._body() if method == 'POST' else None)
            status = HTTPStatus.OK
        except RequestError as exc:
            output, status = {'error': str(exc)}, exc.status
        except (UnknownManifest, UnknownAttempt) as exc:
            output, status = {'error': str(exc)}, HTTPStatus.NOT_FOUND
        except RegistryConflict as exc:
            output, status = {'error': str(exc)}, HTTPStatus.CONFLICT
        except (RepairRejected, PolicyError) as exc:
            output, status = {'error': str(exc), 'reason': getattr(exc, 'reason', None)}, HTTPStatus.UNPROCESSABLE_ENTITY
        except (ValueError, RecursionError) as exc:
            output, status = {'error': str(exc)}, HTTPStatus.BAD_REQUEST
        except sqlite3.OperationalError:
            output, status = {'error': 'dispatch register unavailable'}, HTTPStatus.SERVICE_UNAVAILABLE
        data = json.dumps(output, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        self._handle('GET')

    def do_POST(self) -> None:
        self._handle('POST')


def server(database: str | Path, host: str, port: int) -> ThreadingHTTPServer:
    handler = type('BoundDeskHandler', (DeskHandler,), {'desk': Desk(database)})
    return ThreadingHTTPServer((host, port), handler)
