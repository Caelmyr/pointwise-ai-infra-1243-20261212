"""Durable gate identifiers with original evidence and issuance timestamps.

Three records share this module: formal permits, temporary inspection permits
and inspection reservations.  Every identifier is derived from the manifest,
the generation, the container and the kind, so a retry can only ever produce
one row even across concurrent processes.  Rows are never updated or deleted;
a reservation moves to ``redeemed`` exactly once.
"""

from datetime import datetime, timezone
from hashlib import sha256
import sqlite3

from .contracts import Presentation


def identifier(prefix: str, *keys: str) -> str:
    digest = sha256('\x00'.join(keys).encode('utf-8')).hexdigest()
    return f'{prefix}-{digest[:24]}'


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def permit(db: sqlite3.Connection, plan, container: str, digest: str, kind: str) -> tuple[dict, bool]:
    permit_id = identifier('permit', plan.manifest, str(plan.generation), container, kind)
    cursor = db.execute('INSERT INTO permits (permit_id, manifest, voyage, generation, container, kind, purpose, '
                        'issued_at, source_digest) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) '
                        'ON CONFLICT (permit_id) DO NOTHING',
                        (permit_id, plan.manifest, plan.voyage, plan.generation, container, kind,
                         'inspection', utc_now(), digest))
    row = db.execute('SELECT * FROM permits WHERE permit_id=?', (permit_id,)).fetchone()
    return dict(row), cursor.rowcount == 0


def formal_permits(db: sqlite3.Connection, manifest: str) -> list[dict]:
    rows = db.execute("SELECT * FROM permits WHERE manifest=? AND kind='formal' ORDER BY container", (manifest,))
    return [dict(row) for row in rows]


def temporary_permit(db: sqlite3.Connection, plan, container: str) -> dict | None:
    row = db.execute("SELECT * FROM permits WHERE manifest=? AND container=? AND kind='temporary' "
                     "ORDER BY issued_at DESC LIMIT 1", (plan.manifest, container)).fetchone()
    return dict(row) if row is not None else None


def seal(db: sqlite3.Connection, plan, digest: str) -> tuple[dict, bool]:
    seal_id = identifier('seal', plan.manifest, str(plan.generation))
    cursor = db.execute('INSERT INTO seals VALUES (?, ?, ?, ?) ON CONFLICT (manifest) DO NOTHING',
                        (plan.manifest, seal_id, utc_now(), digest))
    row = db.execute('SELECT * FROM seals WHERE manifest=?', (plan.manifest,)).fetchone()
    return dict(row), cursor.rowcount == 0


def reserve(db: sqlite3.Connection, record: dict, digest: str) -> tuple[dict, bool]:
    """Write one inspection reservation for a permit; idempotent per box."""
    appointment_id = identifier('appointment', record['manifest'], str(record['generation']), record['container'])
    cursor = db.execute('INSERT INTO appointments (appointment_id, permit_id, manifest, voyage, generation, '
                        'container, purpose, status, issued_at, source_digest) '
                        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (appointment_id) DO NOTHING',
                        (appointment_id, record['permit_id'], record['manifest'], record['voyage'],
                         record['generation'], record['container'], 'inspection', 'reserved',
                         utc_now(), digest))
    row = db.execute('SELECT * FROM appointments WHERE appointment_id=?', (appointment_id,)).fetchone()
    return dict(row), cursor.rowcount == 0


def redeem(db: sqlite3.Connection, appointment_id: str, digest: str) -> tuple[dict, bool]:
    """Move a reserved appointment to redeemed once, returning the receipt."""
    cursor = db.execute("UPDATE appointments SET status='redeemed', redeemed_at=? "
                        "WHERE appointment_id=? AND status='reserved'", (utc_now(), appointment_id))
    row = db.execute('SELECT * FROM appointments WHERE appointment_id=?', (appointment_id,)).fetchone()
    return dict(row), cursor.rowcount == 0


def appointment(db: sqlite3.Connection, appointment_id: str) -> dict | None:
    row = db.execute('SELECT * FROM appointments WHERE appointment_id=?', (appointment_id,)).fetchone()
    return dict(row) if row is not None else None


def appointment_for(db: sqlite3.Connection, manifest: str, container: str) -> dict | None:
    row = db.execute('SELECT * FROM appointments WHERE manifest=? AND container=? AND purpose=? ',
                     (manifest, container, 'inspection')).fetchone()
    return dict(row) if row is not None else None


def appointments(db: sqlite3.Connection, manifest: str) -> list[dict]:
    rows = db.execute('SELECT * FROM appointments WHERE manifest=? ORDER BY container', (manifest,))
    return [dict(row) for row in rows]


def audit(db: sqlite3.Connection, manifest: str) -> dict:
    permits = db.execute('SELECT * FROM permits WHERE manifest=? ORDER BY kind DESC, container', (manifest,))
    sealed = db.execute('SELECT * FROM seals WHERE manifest=?', (manifest,)).fetchone()
    return dict(manifest=manifest, permits=[dict(row) for row in permits],
                appointments=appointments(db, manifest), seal=dict(sealed) if sealed else None)


def presented(db: sqlite3.Connection, permit_id: str) -> dict | None:
    row = db.execute('SELECT * FROM permits WHERE permit_id=?', (permit_id,)).fetchone()
    return dict(row) if row is not None else None


def same_claim(record: dict, presentation: Presentation) -> bool:
    return (record['manifest'] == presentation.manifest and record['container'] == presentation.container
            and record['voyage'] == presentation.voyage and record['purpose'] == presentation.purpose)
