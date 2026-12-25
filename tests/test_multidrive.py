"""Unit and HTTP API tests for ZDL v3.2.0 multi-drive storage & overflow failover."""
import base64
import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cleaner
import drive_control
import fileops
import health_alerts
import reels
import storage_drives
import torrent_add
from server import APIError, Desk, Handler, Server, digest


def _bencode_torrent(name=b'sample.bin', length=1024):
    info = b'd6:lengthi' + str(length).encode() + b'e4:name' + str(len(name)).encode() + b':' + name + b'e'
    return b'd4:infow'.replace(b'w', info[1:]) if False else (b'd4:info' + info + b'e')


class MultiDriveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.m1 = root / 'ssd1'
        self.m2 = root / 'ssd2'
        (self.m1 / 'Zedair').mkdir(parents=True)
        (self.m2 / 'Zedair').mkdir(parents=True)
        self.desk = Desk({
            'state': str(root / 'state'),
            'mount': str(self.m1),
            'require_mount': False,
            'setup_key_hash': digest('test-setup-key'),
            'drives': [
                {'id': 'primary', 'label': 'Primary Drive', 'mount': str(self.m1), 'require_mount': False},
                {'id': 'drive-2', 'label': 'Media 2TB', 'mount': str(self.m2), 'require_mount': False},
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

    def test_version_and_legacy_single_drive_compatibility(self):
        snap = self.desk.snapshot()
        self.assertEqual(snap['version'], '3.2.0')
        self.assertEqual(snap['about']['semver'], {'major': 3, 'minor': 2, 'patch': 0})

        with tempfile.TemporaryDirectory() as single_tmp:
            r = Path(single_tmp)
            (r / 'mount/Zedair').mkdir(parents=True)
            single = Desk({'state': str(r / 'state'), 'mount': str(r / 'mount'), 'require_mount': False})
            try:
                self.assertEqual([d.id for d in single.drives_list], ['primary'])
                self.assertEqual(single.root, (r / 'mount/Zedair').resolve())
                self.assertEqual(single.snapshot()['drives']['aggregate']['count'], 1)
            finally:
                single.close()

    def test_default_drive_and_overflow_failover(self):
        from types import SimpleNamespace
        def fake_usage(path):
            p = Path(path).resolve()
            if p == (self.m1 / 'Zedair').resolve():
                # 2 GiB free (below default 5 GiB reserve -> full!)
                return SimpleNamespace(total=100 * 1024**3, used=98 * 1024**3, free=2 * 1024**3)
            # 200 GiB free
            return SimpleNamespace(total=500 * 1024**3, used=300 * 1024**3, free=200 * 1024**3)

        with patch('storage_drives.shutil.disk_usage', side_effect=fake_usage):
            # Auto failover enabled -> routes Primary (full) -> drive-2
            picked = storage_drives.select_write_drive(self.desk)
            self.assertEqual(picked['drive'].id, 'drive-2')
            self.assertTrue(picked['failover'])

            summary = self.desk.storage(reserve=True)
            self.assertTrue(summary['ready'])
            self.assertEqual(summary['active_drive'], 'drive-2')
            self.assertTrue(summary['failover_active'])

            # Disable failover -> strict default drive refuses when below reserve
            storage_drives.save_drive_settings(self.desk, {'drive_failover': False})
            with self.assertRaises(APIError):
                storage_drives.select_write_drive(self.desk)
            self.assertFalse(self.desk.storage(reserve=True)['ready'])

            # Switch default to drive-2 directly -> works cleanly even without failover
            storage_drives.save_drive_settings(self.desk, {'default_drive': 'drive-2'})
            picked2 = storage_drives.select_write_drive(self.desk)
            self.assertEqual(picked2['drive'].id, 'drive-2')
            self.assertFalse(picked2['failover'])

    def test_cross_drive_fileops_move_and_copy(self):
        src = self.m1 / 'Zedair/Clips/video.mp4'
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b'ftypmp42-sample-payload')
        (self.m2 / 'Zedair/Archive').mkdir(parents=True, exist_ok=True)
        reels.reindex(self.desk)
        st = src.stat()

        # Cross-drive copy keeps source intact
        res_copy = fileops.manage(self.desk, {
            'action': 'copy',
            'drive': 'primary',
            'target_drive': 'drive-2',
            'path': 'Clips/video.mp4',
            'folder': 'Archive',
            'stamp': f'{st.st_size}:{st.st_mtime_ns}',
        })
        self.assertEqual(res_copy['drive'], 'drive-2')
        self.assertTrue(src.exists())
        self.assertTrue((self.m2 / 'Zedair' / res_copy['path']).exists())

        # Cross-drive move transfers bytes cleanly and unlinks source
        res_move = fileops.manage(self.desk, {
            'action': 'move',
            'drive': 'primary',
            'target_drive': 'drive-2',
            'path': 'Clips/video.mp4',
            'folder': 'Archive',
            'stamp': f'{st.st_size}:{st.st_mtime_ns}',
        })
        self.assertEqual(res_move['drive'], 'drive-2')
        self.assertFalse(src.exists())
        self.assertTrue((self.m2 / 'Zedair' / res_move['path']).exists())
        rows = self.desk.rows("SELECT drive, folder, name FROM file_dates WHERE drive='drive-2'")
        self.assertEqual(len(rows), 2)

    def test_torrent_failover_and_ownership_across_drives(self):
        meta = base64.b64encode(_bencode_torrent(b'big.iso', 20 * 1024**3)).decode()
        added = []
        def rpc(method, args=None):
            if method == 'torrent-add':
                added.append(args)
                return {'torrent-added': {'hashString': 'a' * 40, 'name': 'big.iso'}}
            return {'torrents': []}
        self.desk.rpc.call = rpc

        from types import SimpleNamespace
        def fake_usage(path):
            p = Path(path).resolve()
            if p == (self.m1 / 'Zedair').resolve():
                # 12 GiB free: passes reserve_gib (5) alone, but cannot fit 20 GiB torrent!
                return SimpleNamespace(total=100 * 1024**3, used=88 * 1024**3, free=12 * 1024**3)
            return SimpleNamespace(total=500 * 1024**3, used=200 * 1024**3, free=300 * 1024**3)

        with patch('storage_drives.shutil.disk_usage', side_effect=fake_usage):
            res = torrent_add.add(self.desk, {'metainfo': meta, 'folder': 'Torrents', 'paused': True})
        self.assertEqual(res['drive'], 'drive-2')
        self.assertTrue(res['failover'])
        self.assertTrue(Path(added[0]['download-dir']).is_relative_to(self.m2 / 'Zedair'))
        self.assertTrue(self.desk.owned_torrent({'downloadDir': str(self.m2 / 'Zedair/Torrents')}))

    def test_cross_drive_duplicates_and_reels_catalog(self):
        f1 = self.m1 / 'Zedair/A/same.jpg'
        f2 = self.m2 / 'Zedair/B/same.jpg'
        f1.parent.mkdir(parents=True, exist_ok=True)
        f2.parent.mkdir(parents=True, exist_ok=True)
        f1.write_bytes(b'\xff\xd8\xff\xe0duplicate-image-data')
        f2.write_bytes(b'\xff\xd8\xff\xe0duplicate-image-data')

        # Cross-drive duplicate scan catches identical copies across primary & drive-2
        scan_result = cleaner.scan(self.desk, {'cancel': threading.Event(), 'bytes': 0, 'detail': ''}, 'duplicates')
        self.desk.tasks.jobs['dup-scan'] = {'id': 'dup-scan', 'kind': 'cleaner-duplicates', 'status': 'done', 'result': scan_result}
        res = cleaner.result(self.desk, 'dup-scan')
        self.assertEqual(res['status'], 'done')
        self.assertEqual(res['groups_total'], 1)
        self.assertEqual({e['drive'] for e in res['entries']}, {'primary', 'drive-2'})

        # Reels indexes both drives and distinguishes preview URLs
        reels.reindex(self.desk)
        feed = reels.feed(self.desk, {'limit': 10})
        self.assertEqual(feed['total'], 2)
        self.assertEqual({item['drive'] for item in feed['items']}, {'primary', 'drive-2'})

    def test_health_alerts_and_drive_control_helpers(self):
        mon = health_alerts.Monitor()
        settings = {
            'health_alerts': True, 'telegram_bot_token': '1:tok',
            'alert_cpu_percent': 95, 'alert_ram_percent': 95,
            'alert_disk_percent': 95, 'alert_temperature_c': 95,
            'alert_sustain_seconds': 60, 'alert_cooldown_minutes': 15,
            'reserve_gib': 5,
        }
        # Primary low (1 GiB), drive-2 healthy (50 GiB) -> no critical alert
        msgs = mon.sample({'drives': [
            {'id': 'primary', 'ready': True, 'enabled': True, 'available': 1 * 1024**3},
            {'id': 'drive-2', 'ready': True, 'enabled': True, 'available': 50 * 1024**3},
        ]}, settings, 100.0)
        self.assertEqual(msgs, [])

        # Both low -> critical alert triggers
        msgs2 = mon.sample({'drives': [
            {'id': 'primary', 'ready': True, 'enabled': True, 'available': 1 * 1024**3},
            {'id': 'drive-2', 'ready': True, 'enabled': True, 'available': 2 * 1024**3},
        ]}, settings, 110.0)
        self.assertEqual(len(msgs2), 1)
        self.assertIn('all ready drives', msgs2[0])

        self.assertEqual(drive_control.slugify('My 2TB Disk!'), 'my-2tb-disk')
        self.assertIn('fmask=0177', drive_control.fstab_entry('1234-ABCD', Path('/srv/zedair-drives/d2'), 'exfat', 999, 999))
        self.assertIn(' ext4 ', drive_control.fstab_entry('1234-ABCD', Path('/srv/zedair-drives/d2'), 'ext4', 999, 999))

    def test_http_drives_api_and_scoped_folders(self):
        (self.m1 / 'Zedair/OnOne.txt').write_text('one')
        (self.m2 / 'Zedair/OnTwo.txt').write_text('two')
        port = self._start_http()
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        conn.request('POST', '/api/setup', body=json.dumps({
            'setup_key': 'test-setup-key', 'username': 'admin', 'password': 'super-secure-password',
        }), headers={'Content-Type': 'application/json'})
        r = conn.getresponse()
        data = json.loads(r.read())
        cookie = r.getheader('Set-Cookie').split(';', 1)[0]
        csrf = data['csrf']

        conn.request('GET', '/api/drives', headers={'Cookie': cookie})
        r_drv = conn.getresponse()
        drv_data = json.loads(r_drv.read())
        self.assertEqual(r_drv.status, 200)
        self.assertEqual(len(drv_data['drives']), 2)

        conn.request('POST', '/api/drives/settings', body=json.dumps({
            'default_drive': 'drive-2',
            'drive_priority': ['drive-2', 'primary'],
            'drive_failover': True,
        }), headers={'Content-Type': 'application/json', 'Cookie': cookie, 'X-Zedair-CSRF': csrf})
        r_save = conn.getresponse()
        saved = json.loads(r_save.read())
        self.assertEqual(r_save.status, 200)
        self.assertEqual(saved['default_drive'], 'drive-2')
        self.assertEqual(saved['drive_priority'], ['drive-2', 'primary'])

        conn.request('GET', '/api/folders?drive=drive-2', headers={'Cookie': cookie})
        r_f2 = conn.getresponse()
        f2 = json.loads(r_f2.read())
        self.assertEqual([e['name'] for e in f2['entries']], ['OnTwo.txt'])
        conn.close()
