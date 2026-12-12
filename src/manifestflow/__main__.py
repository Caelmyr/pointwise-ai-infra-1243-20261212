"""Operator entry point for the CMF2 receiving desk."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from .operations.contracts import PORT
from .operations.dispatch import server
from .operations.service import Desk, demo
from .registry.contracts import POLICIES
from .roster.service import parse
from .terminal.service import bench, export_sample, fuzz
from .wire.service import DEFAULT_READ, reads


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog='manifestflow')
    cli.add_argument('--db', type=Path, default=Path('manifestflow.sqlite'))
    commands = cli.add_subparsers(dest='command', required=True)
    commands.add_parser('active')
    commands.add_parser('register').add_argument('plan', type=Path)
    submit = commands.add_parser('submit')
    submit.add_argument('manifest')
    submit.add_argument('file', type=Path)
    submit.add_argument('--read-size', type=int, default=DEFAULT_READ)
    inspection = commands.add_parser('inspection')
    inspection.add_argument('manifest')
    inspection.add_argument('--digest')
    for action in ('permit', 'seal'):
        gate = commands.add_parser(action)
        gate.add_argument('voyage')
        gate.add_argument('manifest')
        if action == 'permit':
            gate.add_argument('container')
    check = commands.add_parser('verify')
    check.add_argument('permit_id')
    check.add_argument('voyage')
    check.add_argument('manifest')
    check.add_argument('container')
    repair = commands.add_parser('repair')
    repair.add_argument('manifest')
    repair.add_argument('digest')
    repair.add_argument('start', type=int)
    repair.add_argument('end', type=int)
    repair.add_argument('file', type=Path)
    reserve = commands.add_parser('reserve')
    reserve.add_argument('permit_id')
    reserve.add_argument('voyage')
    reserve.add_argument('manifest')
    reserve.add_argument('container')
    redeem = commands.add_parser('redeem')
    redeem.add_argument('appointment_id')
    redeem.add_argument('voyage')
    redeem.add_argument('manifest')
    redeem.add_argument('container')
    policy = commands.add_parser('policy')
    policy.add_argument('setting', nargs='?', choices=POLICIES)
    commands.add_parser('audit').add_argument('manifest')
    commands.add_parser('sample').add_argument('directory', type=Path)
    commands.add_parser('demo').add_argument('--read-size', type=int, default=17)
    benchmark = commands.add_parser('bench')
    benchmark.add_argument('--records', type=int, default=1000)
    benchmark.add_argument('--runs', type=int, default=5)
    benchmark.add_argument('--read-size', type=int, default=DEFAULT_READ)
    replay = commands.add_parser('fuzz')
    replay.add_argument('--seed', type=int, default=778)
    replay.add_argument('--rounds', type=int, default=80)
    serve = commands.add_parser('serve')
    serve.add_argument('--host', default='127.0.0.1')
    serve.add_argument('--port', type=int, default=PORT)
    return cli


def execute(args: argparse.Namespace) -> dict:
    command = args.command
    if command == 'demo':
        return demo(args.read_size)
    if command == 'sample':
        return export_sample(args.directory)
    if command == 'bench':
        return bench(args.records, args.runs, args.read_size)
    if command == 'fuzz':
        return fuzz(args.seed, args.rounds)
    desk = Desk(args.db)
    if command == 'active':
        return desk.active()
    if command == 'register':
        return desk.add(parse(args.plan.read_text(encoding='utf-8')))
    if command == 'submit':
        with args.file.open('rb') as stream:
            return desk.submit(args.manifest, reads(stream, args.read_size))
    if command == 'repair':
        return desk.repair(args.manifest, args.digest, args.start, args.end, args.file.read_bytes())
    if command == 'inspection':
        return desk.inspection(args.manifest, args.digest)
    if command == 'permit':
        return desk.permit(args.voyage, args.manifest, args.container)
    if command == 'seal':
        return desk.seal(args.voyage, args.manifest)
    if command == 'reserve':
        return desk.reserve(args.permit_id, args.voyage, args.manifest, args.container)
    if command == 'redeem':
        return desk.redeem(args.appointment_id, args.voyage, args.manifest, args.container)
    if command == 'verify':
        return desk.verify(args.permit_id, args.voyage, args.manifest, args.container)
    if command == 'policy':
        return desk.policy() if args.setting is None else desk.set_policy(args.setting)
    if command == 'audit':
        return desk.audit(args.manifest)
    raise ValueError('unknown command')


def main() -> int:
    args = parser().parse_args()
    try:
        if args.command == 'serve':
            with server(args.db, args.host, args.port) as service:
                service.serve_forever()
            return 0
        result = execute(args)
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return int(result.get('equal') is False)
    except (ValueError, LookupError, OSError, sqlite3.Error) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == '__main__':
    raise SystemExit(main())
