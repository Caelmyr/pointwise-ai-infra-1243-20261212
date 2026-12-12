"""Atomically persist receipt evidence and advance the active complete plan."""

from collections.abc import Iterator
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from ..intake.contracts import Inspection
from ..roster.contracts import Plan, compact_json
from ..roster.service import load
from .contracts import ActiveManifest, RegistryConflict, Submission, UnknownAttempt, UnknownManifest
from .schema import ensure


class Register:
    def __init__(self, path: str | Path):
        if str(path) == ':memory:':
            raise ValueError('use a database file for a dispatch register')
        self.path = path

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys = ON')
            ensure(db)
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def register(self, plan: Plan) -> bool:
        with self.transaction(write=True) as db:
            row = db.execute('SELECT fingerprint FROM plans WHERE manifest=?', (plan.manifest,)).fetchone()
            if row is not None:
                if row['fingerprint'] != plan.fingerprint:
                    raise RegistryConflict('manifest has a different registered roster')
                return False
            try:
                db.execute('INSERT INTO plans VALUES (?, ?, ?, ?)',
                           (plan.manifest, plan.generation, compact_json(plan.document()), plan.fingerprint))
            except sqlite3.IntegrityError as exc:
                raise RegistryConflict('generation is already registered') from exc
            return True

    def plan(self, manifest: str) -> Plan:
        with self.transaction() as db:
            return self.plan_in(db, manifest)

    @staticmethod
    def plan_in(db: sqlite3.Connection, manifest: str) -> Plan:
        row = db.execute('SELECT document FROM plans WHERE manifest=?', (manifest,)).fetchone()
        if row is None:
            raise UnknownManifest(manifest)
        return load(json.loads(row['document']))

    def record(self, inspection: Inspection) -> Submission:
        manifest, digest = inspection.manifest, inspection.digest
        report = inspection.report()
        with self.transaction(write=True) as db:
            plan = self.plan_in(db, manifest)
            if (plan.voyage, plan.generation, plan.fingerprint) != (
                inspection.voyage, inspection.generation, inspection.plan_fingerprint,
            ):
                raise RegistryConflict('inspection belongs to a different roster')
            cursor = db.execute('INSERT INTO inspections (manifest, digest, report) VALUES (?, ?, ?) '
                                'ON CONFLICT (manifest, digest) DO NOTHING',
                                (manifest, digest, compact_json(report)))
            replayed = cursor.rowcount == 0
            if replayed:
                report = self._report_in(db, manifest, digest)
            active = self.active_in(db)
            if report['complete'] and (active is None or plan.generation > active.plan.generation):
                db.execute('INSERT INTO active_manifest VALUES (1, ?, ?) ON CONFLICT (desk) '
                           'DO UPDATE SET manifest=excluded.manifest, digest=excluded.digest', (manifest, digest))
                return Submission(report, replayed, manifest, digest)
            return Submission(report, replayed, active.plan.manifest if active else None,
                              active.digest if active else None)

    @staticmethod
    def _report_in(db: sqlite3.Connection, manifest: str, digest: str | None) -> dict:
        sql = 'SELECT report FROM inspections WHERE manifest=?'
        parameters = (manifest,)
        if digest is not None:
            sql += ' AND digest=?'
            parameters += (digest,)
        row = db.execute(sql + ' ORDER BY received DESC LIMIT 1', parameters).fetchone()
        if row is None:
            raise UnknownAttempt(f'{manifest}/{digest or "latest"}')
        return json.loads(row['report'])

    def lookup(self, manifest: str, digest: str | None = None) -> dict:
        with self.transaction() as db:
            return self._report_in(db, manifest, digest)

    def active_in(self, db: sqlite3.Connection) -> ActiveManifest | None:
        row = db.execute('SELECT manifest, digest FROM active_manifest WHERE desk=1').fetchone()
        if row is None:
            return None
        manifest = row['manifest']
        return ActiveManifest(self.plan_in(db, manifest), self._report_in(db, manifest, row['digest']))

    def active(self) -> ActiveManifest | None:
        with self.transaction() as db:
            return self.active_in(db)
