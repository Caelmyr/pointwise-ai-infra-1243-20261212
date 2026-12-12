"""On-disk schema for a gate's dispatch register.

Version 2 adds repair patches, reservations and the persisted gate policy.
Version 1 databases are migrated in place: formal permits keep their
identifiers and gain the voyage, generation and purpose they were issued
under.  New permits are identified by kind so a temporary inspection permit
can coexist with the later formal permit for the same box.
"""

import json
import sqlite3

SCHEMA_VERSION = 2

TABLES = """
CREATE TABLE IF NOT EXISTS plans (
    manifest TEXT PRIMARY KEY,
    generation INTEGER NOT NULL UNIQUE,
    document TEXT NOT NULL,
    fingerprint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inspections (
    manifest TEXT NOT NULL REFERENCES plans(manifest),
    digest TEXT NOT NULL,
    report TEXT NOT NULL,
    received INTEGER PRIMARY KEY,
    UNIQUE (manifest, digest)
);
CREATE TABLE IF NOT EXISTS active_manifest (
    desk INTEGER PRIMARY KEY CHECK (desk = 1),
    manifest TEXT NOT NULL,
    digest TEXT NOT NULL,
    FOREIGN KEY (manifest, digest) REFERENCES inspections(manifest, digest)
);
CREATE TABLE IF NOT EXISTS permits (
    permit_id TEXT PRIMARY KEY,
    manifest TEXT NOT NULL,
    voyage TEXT NOT NULL,
    generation INTEGER NOT NULL,
    container TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('formal', 'temporary')),
    purpose TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    source_digest TEXT NOT NULL,
    FOREIGN KEY (manifest, source_digest) REFERENCES inspections(manifest, digest)
);
CREATE UNIQUE INDEX IF NOT EXISTS permits_one_formal
    ON permits(manifest, container) WHERE kind = 'formal';
CREATE UNIQUE INDEX IF NOT EXISTS permits_one_temporary
    ON permits(manifest, container, source_digest) WHERE kind = 'temporary';
CREATE TABLE IF NOT EXISTS seals (
    manifest TEXT PRIMARY KEY,
    seal_id TEXT NOT NULL UNIQUE,
    issued_at TEXT NOT NULL,
    source_digest TEXT NOT NULL,
    FOREIGN KEY (manifest, source_digest) REFERENCES inspections(manifest, digest)
);
CREATE TABLE IF NOT EXISTS repairs (
    manifest TEXT NOT NULL,
    original_digest TEXT NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    replacement_digest TEXT NOT NULL,
    frame_digest TEXT NOT NULL,
    evidence TEXT NOT NULL,
    received INTEGER PRIMARY KEY AUTOINCREMENT,
    UNIQUE (manifest, original_digest, start, end),
    FOREIGN KEY (manifest, original_digest) REFERENCES inspections(manifest, digest)
);
CREATE TABLE IF NOT EXISTS appointments (
    appointment_id TEXT PRIMARY KEY,
    permit_id TEXT NOT NULL REFERENCES permits(permit_id),
    manifest TEXT NOT NULL,
    voyage TEXT NOT NULL,
    generation INTEGER NOT NULL,
    container TEXT NOT NULL,
    purpose TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('reserved', 'redeemed')),
    issued_at TEXT NOT NULL,
    redeemed_at TEXT,
    source_digest TEXT NOT NULL,
    UNIQUE (manifest, container, purpose)
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def ensure(db: sqlite3.Connection) -> None:
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version == SCHEMA_VERSION:
        return
    if version == 0:
        db.executescript('BEGIN IMMEDIATE;\n' + TABLES + f'PRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;')
        return
    if version == 1:
        _migrate_from_v1(db)
        return
    raise ValueError(f'unsupported register schema: {version}')


def _migrate_from_v1(db: sqlite3.Connection) -> None:
    """Rebuild ``permits`` because version 1 keyed it by manifest/container."""
    old = [dict(row) for row in db.execute('SELECT * FROM permits')]
    plans = {row['manifest']: json.loads(row['document']) for row in db.execute('SELECT manifest, document FROM plans')}
    db.execute('PRAGMA foreign_keys = OFF')
    db.execute('BEGIN IMMEDIATE')
    try:
        db.execute('ALTER TABLE permits RENAME TO permits_v1')
        for statement in TABLES.split(';'):
            if statement.strip():
                db.execute(statement)
        for row in old:
            plan = plans[row['manifest']]
            db.execute('INSERT INTO permits(permit_id, manifest, voyage, generation, container, kind, purpose, '
                       'issued_at, source_digest) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (row['permit_id'], row['manifest'], plan['voyage'], plan['generation'], row['container'],
                        'formal', 'inspection', row['issued_at'], row['source_digest']))
        db.execute('DROP TABLE permits_v1')
        db.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.execute('PRAGMA foreign_keys = ON')
