"""Backend unit and HTTP API tests for standalone ZDL Reels (v3.1.0)."""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fileops
import reels
from server import APIError, Desk, Handler, Server, digest


class ReelsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ssd = root / 'ssd'
        (self.ssd / 'Zedair').mkdir(parents=True)
        self.desk = Desk({
            'state': str(root / 'state'),
            'mount': str(self.ssd),
            'require_mount': False,
            'setup_key_hash': digest('test-setup-key'),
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

    def _write_media(self, rel, size=1024):
        p = self.desk.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'\x89PNG\r\n\x1a\n' + (b'x' * max(1, size - 8)))
        return p

    def test_version_semver_is_3_2_0(self):
        snap = self.desk.snapshot()
        self.assertEqual(snap['version'], '3.2.0')
        self.assertEqual(snap['about']['version'], '3.2.0')
        self.assertEqual(snap['about']['semver'], {'major': 3, 'minor': 2, 'patch': 0})

    def test_recursive_subfolder_inclusion_and_exclusion(self):
        self._write_media('Instagram/top.jpg', 4096)
        self._write_media('Instagram/Creators/Alice/clip.mp4', 8192)
        self._write_media('Instagram/Archive/old.jpg', 4096)
        self._write_media('YouTube/other.mp4', 4096)
        self._write_media('Threads/post.webm', 4096)
        self._write_media('Videos/movie.mkv', 4096)
        self._write_media('.incomplete/job1/partial.mp4', 4096)

        res = reels.reindex(self.desk)
        self.assertTrue(res['ready'])
        self.assertEqual(res['total'], 6)

        tree = reels.folder_tree(self.desk)
        by_path = {f['path']: f for f in tree['folders']}
        self.assertEqual(by_path['Instagram']['direct_images'], 1)
        self.assertEqual(by_path['Instagram']['images'], 2)
        self.assertEqual(by_path['Instagram']['videos'], 1)
        self.assertEqual(by_path['Instagram']['total'], 3)
        self.assertEqual(by_path['Instagram/Creators/Alice']['total'], 1)

        # Selecting 'Instagram' includes subfolders recursively, minus exclude_folders
        reels.save_settings(self.desk, {
            'scope': 'selected',
            'folders': ['Instagram'],
            'exclude_folders': ['Instagram/Archive'],
            'media_type': 'all',
            'browser_safe': True,
        })
        feed = reels.feed(self.desk, {'limit': 20})
        paths = {x['path'] for x in feed['items']}
        self.assertEqual(paths, {'Instagram/top.jpg', 'Instagram/Creators/Alice/clip.mp4'})

        # Images only / Videos only filters
        img_feed = reels.feed(self.desk, {'limit': 20, 'media_type': 'image'})
        self.assertEqual({x['path'] for x in img_feed['items']}, {'Instagram/top.jpg'})
        vid_feed = reels.feed(self.desk, {'limit': 20, 'media_type': 'video'})
        self.assertEqual({x['path'] for x in vid_feed['items']}, {'Instagram/Creators/Alice/clip.mp4'})

    def test_browser_safe_min_size_and_unseen_cycling(self):
        self._write_media('Clips/tiny.jpg', 1024)         # 1 KiB
        self._write_media('Clips/full.jpg', 120 * 1024)   # 120 KiB
        self._write_media('Clips/raw.mkv', 120 * 1024)    # not browser safe

        reels.reindex(self.desk)
        reels.save_settings(self.desk, {
            'scope': 'all',
            'min_size_kb': 50,
            'browser_safe': True,
        })
        f1 = reels.feed(self.desk, {'limit': 10})
        self.assertEqual([x['path'] for x in f1['items']], ['Clips/full.jpg'])
        self.assertTrue(f1['cycled'])

        # Allow non-browser-safe containers and small files
        reels.save_settings(self.desk, {
            'scope': 'all',
            'min_size_kb': 0,
            'browser_safe': False,
        })
        batch1 = reels.feed(self.desk, {'limit': 2})
        self.assertEqual(len(batch1['items']), 2)
        seen = [x['path'] for x in batch1['items']]
        batch2 = reels.feed(self.desk, {'limit': 2, 'seen': seen})
        self.assertEqual(batch2['items'][0]['path'], list({'Clips/tiny.jpg', 'Clips/full.jpg', 'Clips/raw.mkv'} - set(seen))[0])
        self.assertTrue(batch2['cycled'])

    def test_incremental_sync_on_manage_and_delete(self):
        p = self._write_media('Incoming/sample.jpg', 2048)
        reels.reindex(self.desk)
        (self.desk.root / 'Saved').mkdir(parents=True, exist_ok=True)
        st = p.stat()
        fileops.manage(self.desk, {
            'path': 'Incoming/sample.jpg',
            'action': 'move',
            'folder': 'Saved',
            'stamp': f'{st.st_size}:{st.st_mtime_ns}',
        })
        paths = [r['path'] for r in self.desk.rows('SELECT path FROM reels_media')]
        self.assertEqual(paths, ['Saved/sample.jpg'])

        self.desk.delete_file({
            'confirm': True,
            'path': 'Saved/sample.jpg',
            'stamp': f"{(self.desk.root / 'Saved/sample.jpg').stat().st_size}:{(self.desk.root / 'Saved/sample.jpg').stat().st_mtime_ns}",
        })
        self.assertEqual(self.desk.rows('SELECT path FROM reels_media'), [])

    def test_checked_settings_rejects_traversal_and_invalid_values(self):
        with self.assertRaises((ValueError, APIError)):
            reels.checked_settings({'folders': ['../escape']})
        with self.assertRaises(ValueError):
            reels.checked_settings({'media_type': 'audio'})
        with self.assertRaises(ValueError):
            reels.checked_settings({'auto_advance_sec': 7})
        with self.assertRaises(ValueError):
            reels.checked_settings({'preload_count': 99})

    def test_http_endpoints_auth_csrf_and_preview_cache(self):
        img = self._write_media('Shots/pic.png', 2048)
        port = self._start_http()

        # Unauthenticated API call -> 401; static shell -> 200
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        conn.request('GET', '/reels')
        r_html = conn.getresponse()
        r_html.read()
        self.assertEqual(r_html.status, 200)
        self.assertIn("blob:", r_html.getheader('Content-Security-Policy'))

        conn.request('GET', '/api/reels/settings')
        r_unauth = conn.getresponse()
        r_unauth.read()
        self.assertEqual(r_unauth.status, 401)

        # Setup admin session
        body = json.dumps({'setup_key': 'test-setup-key', 'username': 'admin', 'password': 'super-secure-password'})
        conn.request('POST', '/api/setup', body=body, headers={'Content-Type': 'application/json'})
        r_setup = conn.getresponse()
        setup_data = json.loads(r_setup.read())
        self.assertEqual(r_setup.status, 200)
        cookie = r_setup.getheader('Set-Cookie').split(';', 1)[0]
        csrf = setup_data['csrf']

        # Missing CSRF -> 403
        conn.request('POST', '/api/reels/reindex', body='{}', headers={'Content-Type': 'application/json', 'Cookie': cookie})
        r_nocsrf = conn.getresponse()
        r_nocsrf.read()
        self.assertEqual(r_nocsrf.status, 403)

        # Authorized feed + preview Cache-Control with matching stamp
        conn.request('POST', '/api/reels/feed', body=json.dumps({'limit': 5}), headers={
            'Content-Type': 'application/json',
            'Cookie': cookie,
            'X-Zedair-CSRF': csrf,
        })
        r_feed = conn.getresponse()
        feed_data = json.loads(r_feed.read())
        self.assertEqual(r_feed.status, 200)
        self.assertEqual(len(feed_data['items']), 1)

        item_url = feed_data['items'][0]['url']
        conn.request('GET', item_url, headers={'Cookie': cookie})
        r_prev = conn.getresponse()
        r_prev.read()
        self.assertEqual(r_prev.status, 200)
        self.assertEqual(r_prev.getheader('Cache-Control'), 'private, max-age=600')

        # Mismatched stamp falls back to no-store
        conn.request('GET', '/api/preview?path=Shots/pic.png&v=stale', headers={'Cookie': cookie})
        r_stale = conn.getresponse()
        r_stale.read()
        self.assertEqual(r_stale.status, 200)
        self.assertEqual(r_stale.getheader('Cache-Control'), 'no-store')
        conn.close()
