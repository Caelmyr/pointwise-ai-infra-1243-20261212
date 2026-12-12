"""Durable gate identifiers with original evidence and issuance timestamps."""

from datetime import datetime, timezone
from hashlib import sha256
import sqlite3

from .contracts import Presentation


def identifier(prefix: str, *keys: str) -> str:
    digest = sha256('\x00'.join(keys).encode('utf-8')).hexdigest()
    return f'{prefix}-{digest[:24]}'


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def permit(db: sqlite3.Connection, manifest: str, container: str, digest: str) -> tuple[dict, bool]:
    created = db.execute('INSERT INTO permits VALUES (?, ?, ?, ?, ?) '
                         'ON CONFLICT (manifest, container) DO NOTHING',
                         (manifest, container, identifier('permit', manifest, container), utc_now(), digest))
    row = db.execute('SELECT * FROM permits WHERE manifest=? AND container=?', (manifest, container)).fetchone()
    return dict(row), created.rowcount == 0


def seal(db: sqlite3.Connection, manifest: str, digest: str) -> tuple[dict, bool]:
    created = db.execute('INSERT INTO seals VALUES (?, ?, ?, ?) ON CONFLICT (manifest) DO NOTHING',
                         (manifest, identifier('seal', manifest), utc_now(), digest))
    row = db.execute('SELECT * FROM seals WHERE manifest=?', (manifest,)).fetchone()
    return dict(row), created.rowcount == 0


def audit(db: sqlite3.Connection, manifest: str) -> dict:
    permits = db.execute('SELECT * FROM permits WHERE manifest=? ORDER BY container', (manifest,))
    sealed = db.execute('SELECT * FROM seals WHERE manifest=?', (manifest,)).fetchone()
    return dict(manifest=manifest, permits=[dict(row) for row in permits], seal=dict(sealed) if sealed else None)


def presented(db: sqlite3.Connection, permit_id: str) -> dict | None:
    row = db.execute('SELECT * FROM permits WHERE permit_id=?', (permit_id,)).fetchone()
    return dict(row) if row is not None else None


def same_claim(record: dict, presentation: Presentation) -> bool:
    return record['manifest'] == presentation.manifest and record['container'] == presentation.container
