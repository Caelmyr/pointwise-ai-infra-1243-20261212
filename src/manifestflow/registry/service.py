"""Atomically persist receipt evidence and advance the active complete plan."""

from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from ..intake.contracts import Inspection
from ..intake.repair import patched_report, validate
from ..roster.contracts import Plan, compact_json
from ..roster.service import load
from .contracts import (
    DEFAULT_POLICY, POLICIES, ActiveManifest, PolicyError, RegistryConflict, RepairOutcome, RepairRequest,
    Submission, UnknownAttempt, UnknownManifest,
)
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
            return self._advance(db, plan, report, replayed, digest)

    def _advance(self, db: sqlite3.Connection, plan: Plan, report: dict, replayed: bool,
                 receipt_digest: str) -> Submission:
        """Adopt a complete receipt when it is the newest complete generation.

        The active pointer always references the stored original receipt;
        repairs contribute through their immutable patch rows.
        """
        active = self.active_in(db)
        if report['complete'] and (active is None or plan.generation > active.plan.generation):
            db.execute('INSERT INTO active_manifest VALUES (1, ?, ?) ON CONFLICT (desk) '
                       'DO UPDATE SET manifest=excluded.manifest, digest=excluded.digest',
                       (plan.manifest, receipt_digest))
            return Submission(report, replayed, plan.manifest, receipt_digest)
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

    def lookup_effective(self, manifest: str, digest: str | None = None) -> dict:
        with self.transaction() as db:
            original = self._report_in(db, manifest, digest)
            plan = self.plan_in(db, manifest)
            patches = self.repairs_in(db, manifest, original['digest'])
            return patched_report(plan, original, patches) if patches else original

    @staticmethod
    def repairs_in(db: sqlite3.Connection, manifest: str, digest: str) -> list[dict]:
        rows = db.execute('SELECT start, end, replacement_digest, frame_digest, evidence FROM repairs '
                          'WHERE manifest=? AND original_digest=? ORDER BY start',
                          (manifest, digest))
        return [dict(row) for row in rows]

    def repair(self, request: RepairRequest) -> RepairOutcome:
        with self.transaction(write=True) as db:
            plan = self.plan_in(db, request.manifest)
            original = self._report_in(db, request.manifest, request.digest)
            existing = self.repairs_in(db, request.manifest, request.digest)
            same_range = [patch for patch in existing
                          if patch['start'] == request.start and patch['end'] == request.end]
            if same_range:
                stored = same_range[0]
                if stored['replacement_digest'] == sha256(request.replacement).hexdigest():
                    report = patched_report(plan, original, existing)
                    active = self.active_in(db)
                    patch = dict(range=[stored['start'], stored['end']], frame_digest=stored['frame_digest'],
                                 replacement_digest=stored['replacement_digest'], replayed=True)
                    return RepairOutcome(report, patch, True, self._is_current(plan, active),
                                         active.plan.manifest if active else None,
                                         active.digest if active else None)
                raise RegistryConflict('a different replacement was already accepted for this range')
            for patch in existing:
                if patch['start'] < request.end and request.start < patch['end']:
                    raise RegistryConflict('repair range overlaps an already accepted patch')
            # The original row is immutable, so validation can run under this
            # short lock without blocking another desk process for long.
            row, patch = validate(plan, original, request.start, request.end, request.replacement)
            try:
                db.execute('INSERT INTO repairs (manifest, original_digest, start, end, replacement_digest, '
                           'frame_digest, evidence) VALUES (?, ?, ?, ?, ?, ?, ?)',
                           (request.manifest, request.digest, request.start, request.end,
                            patch['replacement_digest'], patch['frame_digest'], compact_json(row)))
            except sqlite3.IntegrityError as exc:
                raise RegistryConflict('repair range already recorded') from exc
            stored = self.repairs_in(db, request.manifest, request.digest)
            report = patched_report(plan, original, stored)
            submission = self._advance(db, plan, report, False, request.digest)
            return RepairOutcome(report, dict(patch, range=[request.start, request.end]), False,
                                 submission.active_digest == request.digest,
                                 submission.active_manifest, submission.active_digest)

    @staticmethod
    def _is_current(plan: Plan, active: ActiveManifest | None) -> bool:
        return active is not None and active.plan.manifest == plan.manifest

    def policy(self) -> str:
        with self.transaction() as db:
            return self._policy_in(db)

    @staticmethod
    def _policy_in(db: sqlite3.Connection) -> str:
        row = db.execute('SELECT value FROM settings WHERE key=?', ('gate_policy',)).fetchone()
        return row['value'] if row is not None else DEFAULT_POLICY

    def set_policy(self, policy: str) -> str:
        if policy not in POLICIES:
            raise PolicyError(f'policy must be one of {list(POLICIES)}')
        with self.transaction(write=True) as db:
            db.execute('INSERT INTO settings VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value=excluded.value',
                       ('gate_policy', policy))
            return policy

    def active_in(self, db: sqlite3.Connection) -> ActiveManifest | None:
        """The active generation, with repairs folded into its report."""
        row = db.execute('SELECT manifest, digest FROM active_manifest WHERE desk=1').fetchone()
        if row is None:
            return None
        manifest = row['manifest']
        original = self._report_in(db, manifest, row['digest'])
        patches = self.repairs_in(db, manifest, row['digest'])
        report = patched_report(self.plan_in(db, manifest), original, patches) if patches else original
        return ActiveManifest(self.plan_in(db, manifest), report, row['digest'])

    def active(self) -> ActiveManifest | None:
        with self.transaction() as db:
            return self.active_in(db)
