"""Unit and HTTP API tests for predefined domain-to-folder routing rules."""
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import folder_rules
from server import Desk, Handler, Server, digest, safe_relative


class FolderRulesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / 'ssd/Zedair').mkdir(parents=True)
        (root / 'ssd2/Zedair').mkdir(parents=True)
        self.desk = Desk({
            'state': str(root / 'state'),
            'mount': str(root / 'ssd'),
            'require_mount': False,
            'setup_key_hash': digest('test-rules-key'),
            'drives': [
                {'id': 'primary', 'label': 'Primary', 'mount': str(root / 'ssd')},
                {'id': 'drive-2', 'label': 'Archive 2TB', 'mount': str(root / 'ssd2')},
            ],
        })
        self.desk.rpc.call = lambda *a, **k: {'torrents': []}
        self.server = None
        self.thread = None

    def tearDown(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
        self.desk.close()
        self.tmp.cleanup()

    def _start_http(self):
        self.server = Server(('127.0.0.1', 0), Handler)
        self.server.desk = self.desk
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self.server.server_port

    def _http(self, port, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode()
            hdrs['Content-Type'] = 'application/json'
        conn.request(method, path, raw, hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp, json.loads(data.decode()) if data else {}

    def _auth_headers(self, port):
        resp, _ = self._http(port, 'POST', '/api/setup', {
            'setup_key': 'test-rules-key',
            'username': 'admin',
            'password': 'very-long-test-password',
        })
        self.assertEqual(resp.status, 200)
        cookie = resp.getheader('Set-Cookie').split(';', 1)[0]
        _, auth = self._http(port, 'GET', '/api/auth', headers={'Cookie': cookie})
        return {'Cookie': cookie, 'X-Zedair-CSRF': auth['csrf']}

    def test_multi_domain_presets_specificity_and_validation(self):
        # Multiple domains in one rule pointing to the same nested folder
        res = folder_rules.manage(self.desk, {
            'action': 'save',
            'name': 'Shared Clips',
            'domains': 'https://www.Clips.Example.com/watch, media.example.net, *.short.link',
            'folder': 'Social/Clips',
            'drive': 'drive-2',
        }, safe_relative)
        self.assertEqual(len(res['rules']), 1)
        rule = res['rule']
        self.assertEqual(rule['domains'], ['clips.example.com', 'media.example.net', 'short.link'])
        self.assertEqual(rule['folder'], 'Social/Clips')
        self.assertEqual(rule['drive'], 'drive-2')

        # Second distinct rule CAN point to the same destination folder
        res2 = folder_rules.manage(self.desk, {
            'action': 'save',
            'domains': 'other.example.org',
            'folder': 'Social/Clips',
        }, safe_relative)
        self.assertEqual(len(res2['rules']), 2)

        # More-specific subdomain rule coexists and wins for that subdomain
        folder_rules.manage(self.desk, {
            'action': 'save',
            'domains': 'vip.clips.example.com',
            'folder': 'Social/VIP',
        }, safe_relative)

        # Duplicate identical domain across two rules is rejected cleanly
        with self.assertRaises(ValueError):
            folder_rules.manage(self.desk, {
                'action': 'save',
                'domains': 'media.example.net',
                'folder': 'Other/Dup',
            }, safe_relative)

        # Invalid folder path traversal & invalid hostnames rejected
        for bad_domains, bad_folder in (
            ('not-a-domain', 'Valid'),
            ('valid.example.com', '../escape'),
            ('valid.example.com', ''),
        ):
            with self.assertRaises(Exception):
                folder_rules.manage(self.desk, {
                    'action': 'save',
                    'domains': bad_domains,
                    'folder': bad_folder,
                }, safe_relative)

        # Specificity & unmatched domain check
        self.assertEqual(folder_rules.resolve_preset(self.desk, 'https://vip.clips.example.com/1')['folder'], 'Social/VIP')
        m2 = folder_rules.resolve_preset(self.desk, 'https://cdn.media.example.net/v.mp4')
        self.assertTrue(m2['has_preset'])
        self.assertEqual((m2['folder'], m2['drive']), ('Social/Clips', 'drive-2'))
        unmatched = folder_rules.resolve_preset(self.desk, 'https://unconfigured.example/a')
        self.assertFalse(unmatched['has_preset'])
        self.assertEqual(unmatched['source'], 'none')

    def test_add_jobs_applies_domain_presets_and_optional_drive(self):
        folder_rules.manage(self.desk, {
            'action': 'save',
            'domains': 'stream.example.org, clip.example.net',
            'folder': 'Media/Streams',
            'drive': 'drive-2',
        }, safe_relative)
        with patch('server.validate_url'):
            res = self.desk.add_jobs({
                'urls': [
                    'https://stream.example.org/watch/1',
                    'https://clip.example.net/video/2',
                    'https://www.youtube.com/watch?v=abc123',
                ],
                'folder': '',
            })
        jobs = [self.desk.job(jid) for jid in res['ids']]
        self.assertEqual(jobs[0]['subdir'], 'Media/Streams')
        self.assertEqual(jobs[0]['drive'], 'drive-2')
        self.assertEqual(jobs[1]['subdir'], 'Media/Streams')
        self.assertEqual(jobs[1]['drive'], 'drive-2')
        self.assertEqual(jobs[2]['subdir'], 'YouTube')
        self.assertEqual(jobs[2]['drive'], '')

        # Explicit folder_selected=True still downloads to drive root cleanly
        with patch('server.validate_url'):
            root_res = self.desk.add_jobs({
                'urls': ['https://stream.example.org/root'],
                'folder': '',
                'folder_selected': True,
            })
        self.assertEqual(self.desk.job(root_res['ids'][0])['subdir'], '')

    def test_http_endpoints_and_snapshot_exposure(self):
        port = self._start_http()
        hdrs = self._auth_headers(port)
        r, data = self._http(port, 'POST', '/api/folder-rules', {
            'action': 'save',
            'domains': 'alpha.example.com, beta.example.org',
            'folder': 'PresetFolder',
        }, hdrs)
        self.assertEqual(r.status, 200)
        self.assertEqual(len(data['rules']), 1)
        rid = data['rule']['id']

        r, matched = self._http(port, 'POST', '/api/folder-rules', {
            'action': 'match',
            'url': 'https://sub.beta.example.org/video/9',
        }, hdrs)
        self.assertEqual(r.status, 200)
        self.assertTrue(matched['has_preset'])
        self.assertEqual(matched['folder'], 'PresetFolder')

        _, snap = self._http(port, 'GET', '/api/state', headers=hdrs)
        self.assertEqual(len(snap['folder_rules']), 1)
        self.assertEqual(snap['plugin_stats'], {'total': 0, 'enabled': 0})

        r, after = self._http(port, 'POST', '/api/folder-rules', {'action': 'delete', 'id': rid}, hdrs)
        self.assertEqual(r.status, 200)
        self.assertEqual(after['rules'], [])


if __name__ == '__main__':
    unittest.main()
