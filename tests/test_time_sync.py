"""Console-level server time calibration, independent of the selected activity."""
import json
from http.server import ThreadingHTTPServer
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

from backend.core.service import time_sync
from backend.core.service.panel import make_handler
from backend.core.service.static import static_response


class _Hub:
    def resolve(self, key=None):
        raise AssertionError('server time must not resolve a device workspace')


class TimeSyncTests(unittest.TestCase):
    def test_millisecond_server_offset_uses_configured_field(self):
        calls = []

        def fetch(url, timeout_s):
            calls.append(url)
            return {'data': {'t': str(int(time_sync.time.time() * 1000) + 250)}}

        result = time_sync.sync_time('taobao', samples=3, fetch=fetch)
        self.assertEqual(calls, [time_sync.time_server('taobao').url] * 3)
        self.assertEqual(result['server'], 'taobao')
        self.assertEqual(result['precision_ms'], 1)
        self.assertEqual(result['samples'], 3)
        self.assertAlmostEqual(result['offset_ms'], 250, delta=100)

    def test_second_resolution_server_reports_coarse_precision(self):
        def fetch(url, timeout_s):
            return {'code': 0, 'data': {'now': int(time_sync.time.time()) + 10}}

        result = time_sync.sync_time('bilibili', samples=2, fetch=fetch)
        self.assertEqual(result['precision_ms'], 1000)
        self.assertAlmostEqual(result['offset_ms'], 10_000, delta=1000)

    def test_default_unknown_and_unreachable_servers(self):
        self.assertEqual(time_sync.time_server(None).id, time_sync.TIME_SERVERS[0].id)
        with self.assertRaisesRegex(ValueError, '未知时间服务器'):
            time_sync.time_server('missing')

        def broken(url, timeout_s):
            if 'damai' in url:
                raise OSError('offline')
            return {'data': {}}

        for server in ('damai', 'taobao'):
            with self.subTest(server=server), self.assertRaisesRegex(RuntimeError, '时间校对'):
                time_sync.sync_time(server, samples=2, fetch=broken)

    def test_clock_component_is_served(self):
        body, mime = static_response('/js/components/server-clock.js')
        self.assertIn('text/javascript', mime)
        self.assertTrue(body.startswith(b"'use strict'"))


class TimeSyncHttpTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(_Hub(), 'test-token'))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def get(self, path):
        try:
            with urlopen(self.base + path, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_lists_servers_and_syncs_without_a_device_or_activity(self):
        status, body = self.get('/api/server_time')
        self.assertEqual(status, 200)
        self.assertEqual([item['id'] for item in body['servers']], ['damai', 'taobao', 'bilibili'])
        fake = {'server': 'bilibili', 'offset_ms': 12.0}
        with patch.object(time_sync, 'sync_time', return_value=fake) as sync:
            status, body = self.get('/api/server_time?server=bilibili&device=default')
        self.assertEqual((status, body), (200, fake))
        sync.assert_called_once_with('bilibili')

    def test_unknown_and_unreachable_servers_return_errors(self):
        self.assertEqual(self.get('/api/server_time?server=missing')[0], 400)
        with patch.object(time_sync, 'sync_time', side_effect=RuntimeError('无法连接')):
            status, body = self.get('/api/server_time?server=damai')
        self.assertEqual((status, body['error']), (502, '无法连接'))


if __name__ == '__main__':
    unittest.main()
