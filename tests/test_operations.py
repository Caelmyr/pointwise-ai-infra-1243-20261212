from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from threading import Thread
import json
import tempfile
import unittest

from manifestflow.operations.contracts import RequestError, Upload
from manifestflow.operations.dispatch import dispatch, server
from manifestflow.operations.service import Desk, demo
from manifestflow.terminal.traffic import rehearsal


class TestDesk(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / 'system.sqlite'
        self.desk = Desk(self.database)
        self.example = rehearsal()
        self.plan = self.example.current.plan

    def test_route_list_names_public_operations(self):
        routes = dispatch(self.desk, 'GET', '/routes')['routes']
        self.assertIn('POST /submit', routes)
        self.assertIn('POST /verify', routes)
        self.assertEqual(dispatch(self.desk, 'GET', '/healthz'), {'status': 'ok'})
        with self.assertRaises(RequestError):
            dispatch(self.desk, 'GET', '/submit')

    def test_upload_body_does_not_read_past_declared_length(self):
        raw = BytesIO(b'abcnext')
        upload = Upload(raw, 3)
        self.assertEqual(upload.read(50), b'abc')
        self.assertEqual(upload.read(50), b'')
        self.assertEqual(raw.read(), b'next')

    def test_premature_upload_eof_leaves_no_receipt(self):
        self.desk.add(self.plan)
        raw = self.example.current.blob()
        with self.assertRaisesRegex(RequestError, 'ended before'):
            dispatch(self.desk, 'POST', f'/submit?manifest={self.plan.manifest}', Upload(BytesIO(raw), len(raw) + 1))
        self.assertIsNone(self.desk.active()['active'])

    def test_empty_and_repeated_lookup_queries_rejected(self):
        for target in ('/inspection', '/inspection?manifest=', '/inspection?manifest=A&manifest=B'):
            with self.assertRaises(RequestError):
                dispatch(self.desk, 'GET', target)

    def test_demo_routes_advance_only_after_full_receipt(self):
        result = demo(1)
        self.assertFalse(result['partial']['inspection']['complete'])
        self.assertEqual(result['partial']['active_manifest'], 'MFT-SHA-777')
        self.assertFalse(result['before']['new_seal']['sealed'])
        self.assertTrue(result['after']['seal']['sealed'])
        self.assertTrue(result['reopened']['current_seal'])

    def test_http_real_upload_and_gate(self):
        self.desk.add(self.plan)
        application = server(self.database, '127.0.0.1', 0)
        thread = Thread(target=application.serve_forever, kwargs={'poll_interval': .02})
        thread.start()
        conn = HTTPConnection('127.0.0.1', application.server_port, timeout=2)
        try:
            conn.request('POST', f'/submit?manifest={self.plan.manifest}', self.example.current.blob())
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.load(response)['active_manifest'], self.plan.manifest)
            conn.request('POST', '/permit', json.dumps(dict(voyage=self.plan.voyage, manifest=self.plan.manifest,
                                                          container='CNCU2100004')))
            response = conn.getresponse()
            self.assertTrue(json.load(response)['issued'])
        finally:
            conn.close()
            application.shutdown()
            thread.join()
            application.server_close()

    def test_port_default_and_routes_use_operator_scope(self):
        from manifestflow.__main__ import parser
        self.assertEqual(parser().parse_args(['serve']).port, 24721)
        self.desk.add(self.plan)
        body = json.dumps({'voyage': self.plan.voyage, 'manifest': self.plan.manifest}).encode()
        self.assertEqual(dispatch(self.desk, 'POST', '/seal', Upload(BytesIO(body), len(body))),
                         {'sealed': False, 'reason': 'no_active_manifest'})
        extra = json.dumps({'voyage': self.plan.voyage, 'manifest': self.plan.manifest, 'unexpected': 'x'}).encode()
        with self.assertRaises(RequestError):
            dispatch(self.desk, 'POST', '/seal', Upload(BytesIO(extra), len(extra)))

    def test_inspection_route_reads_exact_digest_after_subsequent_receipt(self):
        self.desk.add(self.plan)
        irregular = self.desk.submit(self.plan.manifest, [self.example.damaged()])['inspection']
        complete = self.desk.submit(self.plan.manifest, self.example.current.packets)['inspection']
        by_first = dispatch(self.desk, 'GET', f'/inspection?manifest={self.plan.manifest}&digest={irregular["digest"]}')
        by_latest = dispatch(self.desk, 'GET', f'/inspection?manifest={self.plan.manifest}')
        self.assertFalse(by_first['complete'])
        self.assertEqual(by_first['digest'], irregular['digest'])
        self.assertEqual(by_latest['digest'], complete['digest'])
