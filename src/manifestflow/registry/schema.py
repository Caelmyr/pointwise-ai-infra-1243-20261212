"""First on-disk schema for a gate's dispatch register."""

import sqlite3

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
    manifest TEXT NOT NULL,
    container TEXT NOT NULL,
    permit_id TEXT NOT NULL UNIQUE,
    issued_at TEXT NOT NULL,
    source_digest TEXT NOT NULL,
    PRIMARY KEY (manifest, container),
    FOREIGN KEY (manifest, source_digest) REFERENCES inspections(manifest, digest)
);
CREATE TABLE IF NOT EXISTS seals (
    manifest TEXT PRIMARY KEY,
    seal_id TEXT NOT NULL UNIQUE,
    issued_at TEXT NOT NULL,
    source_digest TEXT NOT NULL,
    FOREIGN KEY (manifest, source_digest) REFERENCES inspections(manifest, digest)
);
"""


def ensure(db: sqlite3.Connection) -> None:
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version == 1:
        return
    if version != 0:
        raise ValueError(f'unsupported register schema: {version}')
    db.executescript('BEGIN IMMEDIATE;\n' + TABLES + 'PRAGMA user_version = 1;\nCOMMIT;')
