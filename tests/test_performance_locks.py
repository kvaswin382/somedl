import gzip
import http.client
import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from test_desk import Fixture
from server import Server, Handler
import activities
import app_time
import fileops
import maintenance
import platforms
import reels
import schedules
import vpn


class PerformanceLockTests(Fixture):
    def test_sqlite_pragmas_indexes_and_8000_row_snapshot_projection(self):
        sync = self.desk.db.execute('PRAGMA synchronous').fetchone()[0]
        temp_store = self.desk.db.execute('PRAGMA temp_store').fetchone()[0]
        self.assertEqual(sync, 1)        # NORMAL
        self.assertEqual(temp_store, 2)  # MEMORY

        indexes = {r[1] for r in self.desk.db.execute("PRAGMA index_list('jobs')").fetchall()}
        self.assertIn('jobs_active_list', indexes)
        self.assertIn('jobs_queue_sched', indexes)

        self.assertNotIn('last_error', self.desk._snapshot_job_sql)

        now_ts = time.time()
        heavy_error = 'ERR_TRACEBACK_' * 250
        rows = []
        for i in range(8000):
            jid = f'{i:012x}'
            if i < 5:
                st = 'running'
                pos = float(i)
            elif i < 15:
                st = 'queued'
                pos = float(100 - i)
            else:
                st = 'done'
                pos = float(i)
            rows.append((
                jid, f'https://example.com/item/{i}', 'video', '', f'Item {i}', 'Example',
                'best', 0, 0, 'auto', st, 1, 0.0, now_ts + i, now_ts + i,
                100.0 if st == 'done' else 0.0, 'Done' if st == 'done' else 'Queued',
                heavy_error if st == 'done' else '', pos,
            ))
        with self.desk.lock:
            self.desk.db.executemany(
                '''INSERT INTO jobs(
                    id,url,kind,folder,name,subdir,quality,playlist,subtitles,cookie_profile,
                    status,attempts,next_try,created,updated,progress,detail,last_error,position
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                rows,
            )
            self.desk.db.commit()

        snap = self.desk.snapshot()
        jobs = snap['jobs']
        self.assertEqual(len(jobs), 8000)
        self.assertTrue(all('last_error' not in j for j in jobs))
        # First 5 must be running ordered by -created; next 10 must be queued ordered by position.
        self.assertEqual([j['status'] for j in jobs[:5]], ['running'] * 5)
        self.assertEqual([j['status'] for j in jobs[5:15]], ['queued'] * 10)
        self.assertEqual([j['position'] for j in jobs[5:15]], sorted([j['position'] for j in jobs[5:15]]))
        self.assertIn('settings', snap)
        self.assertIn('drives', snap)

        self.desk.record_usage(f'{15:012x}', 4096)
        self.desk.flush_usage(force=True)
        usage_rows = self.desk.rows("SELECT domain, bytes FROM usage WHERE domain='example.com'")
        self.assertEqual(usage_rows[0]['bytes'], 4096)

    def test_cookie_status_cache_hits_and_invalidates_cleanly(self):
        platforms._COOKIE_STATUS_CACHE.clear()
        platforms.save_cookies(self.desk.state, 'instagram', {'fields': {'sessionid': 'fixture-sess-123'}})

        with patch('platforms.load_jar', wraps=platforms.load_jar) as wrapped:
            first = platforms.cookie_status(self.desk.state, 'instagram')
            second = platforms.cookie_status(self.desk.state, 'instagram')
            self.assertTrue(first['usable'])
            self.assertEqual(first, second)
            self.assertEqual(wrapped.call_count, 1)

            # Saving new cookies immediately invalidates cache.
            platforms.save_cookies(self.desk.state, 'instagram', {'fields': {'sessionid': 'fixture-sess-456'}})
            wrapped.reset_mock()
            third = platforms.cookie_status(self.desk.state, 'instagram')
            self.assertTrue(third['usable'])
            self.assertEqual(wrapped.call_count, 1)

            # Expiry transition invalidates without waiting for TTL.
            future_exp = int(time.time()) + 10
            expiring_txt = f'# Netscape HTTP Cookie File\n.instagram.com\tTRUE\t/\tTRUE\t{future_exp}\tsessionid\tabc123\n'
            platforms.save_cookies(self.desk.state, 'instagram', {'content': expiring_txt})
            before_exp = platforms.cookie_status(self.desk.state, 'instagram')
            self.assertTrue(before_exp['usable'])
            with patch('platforms.time.time', return_value=future_exp + 5):
                after_exp = platforms.cookie_status(self.desk.state, 'instagram')
                self.assertFalse(after_exp['usable'])

            # Deleting clears cache cleanly.
            platforms.save_cookies(self.desk.state, 'instagram', {'delete': True})
            gone = platforms.cookie_status(self.desk.state, 'instagram')
            self.assertFalse(gone['present'])

    def test_media_tick_releases_desk_lock_while_probing_storage(self):
        with patch('server.validate_url'):
            self.create_job('https://example.com/slow-disk-test')

        entered = threading.Event()
        release = threading.Event()

        def slow_storage(reserve=True, drive=None):
            entered.set()
            release.wait(timeout=4.0)
            return {'ready': False, 'writable': False, 'reason': 'Slow mount probe'}

        self.desk.storage = slow_storage
        worker = threading.Thread(target=self.desk.media_tick, daemon=True)
        worker.start()
        try:
            self.assertTrue(entered.wait(timeout=2.0), 'media_tick did not invoke storage probe')
            # Main session/DB lock must remain completely unblocked while storage() waits.
            acq = self.desk.lock.acquire(blocking=False)
            self.assertTrue(acq, 'desk.lock was held across slow storage syscall!')
            try:
                count = self.desk.rows('SELECT count(*) c FROM jobs')[0]['c']
                self.assertEqual(count, 1)
            finally:
                self.desk.lock.release()
        finally:
            release.set()
            worker.join(timeout=3.0)

    def test_torrent_loop_releases_file_lock_during_rpc_poll(self):
        entered = threading.Event()
        release = threading.Event()

        def slow_rpc(method, arguments=None):
            if method == 'torrent-get':
                entered.set()
                release.wait(timeout=4.0)
                self.desk.stop.set()
            return {'torrents': []}

        self.desk.rpc.call = slow_rpc
        loop = threading.Thread(target=self.desk.torrent_loop, daemon=True)
        loop.start()
        try:
            self.assertTrue(entered.wait(timeout=2.0), 'torrent_loop did not enter RPC call')
            acq = self.desk.file_lock.acquire(blocking=False)
            self.assertTrue(acq, 'file_lock was held across slow Transmission RPC call!')
            if acq:
                self.desk.file_lock.release()
        finally:
            self.desk.stop.set()
            release.set()
            loop.join(timeout=3.0)

    def test_activity_pruning_caps_rows_without_max_scan(self):
        now_ts = time.time()
        with self.desk.lock:
            self.desk.db.executemany(
                'INSERT INTO activity(id,time,event,detail,job,category) VALUES(?,?,?,?,?,?)',
                [(i, now_ts, 'seed', f'entry {i}', '', 'system') for i in range(1, 10010)],
            )
            self.desk.db.commit()
        activities.record(self.desk, 'latest-event', 'final detail')
        rows = self.desk.rows('SELECT count(*) c, min(id) mn, max(id) mx FROM activity')[0]
        self.assertEqual(rows['c'], 10000)
        self.assertEqual(rows['mn'], 11)
        self.assertEqual(rows['mx'], 10010)

    def test_app_time_summary_and_favicon_cache_headers_and_js_polling_guard(self):
        with self.desk.lock:
            self.desk.db.execute(
                "INSERT INTO usage_hourly(hour,domain,bytes,uploaded) VALUES('2026-03-01T12:00','example.com',1024,256)"
            )
            self.desk.db.commit()
        out = app_time.summary(self.desk, 'custom', '2026-03-01', '2026-03-01')
        self.assertEqual(out['total'], 1024)
        self.assertEqual(out['uploaded'], 256)
        self.assertEqual(out['domains'][0]['domain'], 'example.com')

        with patch('server.validate_url'):
            jid = self.create_job('https://example.org/watch')

        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        srv = Server(('127.0.0.1', 0), Handler)
        srv.desk = self.desk
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            self.desk.write('INSERT INTO admin VALUES (1,?,?)', ('admin', 'unused'))
            token, _ = self.desk.new_session()
            with patch('download_http.opener', return_value=None), \
                 patch('download_http.request', return_value=FakeResp(b'\x89PNG\r\n\x1a\nfake')) as req_mock:
                conn = http.client.HTTPConnection('127.0.0.1', srv.server_port, timeout=5)
                conn.request('GET', f'/api/favicon?id={jid}', headers={'Cookie': f'zedair_session={token}'})
                resp = conn.getresponse()
                body = resp.read()
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.getheader('Cache-Control'), 'private, max-age=3600')
                self.assertTrue(body.startswith(b'\x89PNG'))
                self.assertEqual(req_mock.call_count, 1)
                conn.close()
        finally:
            srv.shutdown()
            srv.server_close()
            th.join()

        app_js = (Path(__file__).resolve().parents[1] / 'static' / 'app.js').read_text(encoding='utf-8')
        self.assertNotIn('setInterval(refresh', app_js)
        self.assertIn('refreshPromise', app_js)
        self.assertIn('scheduleNextRefresh', app_js)
        self.assertIn('withBusy', app_js)

    def test_add_jobs_batch_500_and_batch_queue_single_activity(self):
        indexes = {r[1] for r in self.desk.db.execute("PRAGMA index_list('jobs')").fetchall()}
        self.assertIn('jobs_position', indexes)
        self.assertIn('jobs_lane_status', indexes)

        now_ts = time.time()
        seed_rows = [
            (f'{i:012x}', f'https://old.example.com/{i}', 'video', '', f'Old {i}', 'Example',
             'best', 0, 0, 'auto', 'done', 1, 0.0, now_ts - i, now_ts - i, 100.0, 'Done', '', float(i))
            for i in range(1500)
        ]
        with self.desk.lock:
            self.desk.db.executemany(
                '''INSERT INTO jobs(
                    id,url,kind,folder,name,subdir,quality,playlist,subtitles,cookie_profile,
                    status,attempts,next_try,created,updated,progress,detail,last_error,position
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                seed_rows,
            )
            self.desk.db.commit()

        urls = [f'https://batch.example.com/v/{i}.mp4' for i in range(250)]
        with patch('server.validate_url'):
            res = self.desk.add_jobs({'urls': urls, 'folder': 'Batch'}, include_jobs=True)
        self.assertEqual(len(res['ids']), 250)
        self.assertEqual(len(res['jobs']), 250)
        self.assertTrue(all(j['status'] == 'queued' and j['folder'] == 'Batch' for j in res['jobs']))

        before_act = self.desk.rows('SELECT count(*) c FROM activity')[0]['c']
        p_res = self.desk.selected_queue_action({'action': 'pause', 'ids': res['ids']})
        self.assertEqual(p_res['count'], 250)
        after_act = self.desk.rows('SELECT count(*) c FROM activity')[0]['c']
        # Batch operation records 1 summary entry instead of 250 per-row commits.
        self.assertEqual(after_act - before_act, 1)

        rem_res = self.desk.selected_queue_action({'action': 'remove', 'ids': res['ids'], 'confirm': True})
        self.assertEqual(rem_res['count'], 250)
        self.assertEqual(self.desk.rows("SELECT count(*) c FROM jobs WHERE folder='Batch'")[0]['c'], 0)

    def test_schedules_save_releases_desk_lock_across_rclone_probe(self):
        entered = threading.Event()
        release = threading.Event()
        orig_opts = schedules.backup_options

        def blocking_opts(desk, data):
            entered.set()
            release.wait(timeout=4.0)
            return {'remote': 'r1', 'path': '', 'scope': 'system', 'days': 7, 'selected': [], 'archive_format': 'tar', 'compression_level': 1, 'password': ''}

        err_box = []
        def runner():
            try:
                schedules.save(self.desk, {'kind': 'backup', 'enabled': True, 'cron': '0 3 * * *'})
            except Exception as exc:
                err_box.append(exc)

        with patch('schedules.backup_options', side_effect=blocking_opts):
            th = threading.Thread(target=runner, daemon=True)
            th.start()
            try:
                self.assertTrue(entered.wait(timeout=2.0))
                acq = self.desk.lock.acquire(blocking=False)
                self.assertTrue(acq, 'desk.lock was held across schedules backup validation!')
                if acq:
                    self.desk.lock.release()
            finally:
                release.set()
                th.join(timeout=3.0)
        self.assertFalse(err_box, err_box)
        self.assertTrue(callable(orig_opts))

    def test_fileops_manage_batch_single_protection_and_folders_covers_batch(self):
        src_dir = self.desk.root / 'Src'
        dst_dir = self.desk.root / 'Dst'
        src_dir.mkdir(parents=True, exist_ok=True)
        dst_dir.mkdir(parents=True, exist_ok=True)
        files = []
        for i in range(5):
            fp = src_dir / f'clip-{i}.mp4'
            fp.write_bytes(b'data-' + str(i).encode())
            st = fp.stat()
            files.append({'path': f'Src/clip-{i}.mp4', 'stamp': f'{st.st_size}:{st.st_mtime_ns}'})

        with patch('fileops.protection', wraps=fileops.protection) as prot_spy:
            out = fileops.manage_batch(self.desk, {'action': 'copy', 'folder': 'Dst', 'files': files})
            self.assertEqual(out['remaining'], 0)
            self.assertEqual(prot_spy.call_count, 1)

        with self.desk.lock:
            self.desk.db.execute("INSERT OR REPLACE INTO covers(folder,name,drive) VALUES('Src','clip-0.mp4','primary')")
            self.desk.db.commit()

        srv = Server(('127.0.0.1', 0), Handler)
        srv.desk = self.desk
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            self.desk.write('INSERT INTO admin VALUES (1,?,?)', ('admin', 'unused'))
            token, _ = self.desk.new_session()
            with patch.object(self.desk, 'rows', wraps=self.desk.rows) as rows_spy:
                conn = http.client.HTTPConnection('127.0.0.1', srv.server_port, timeout=5)
                conn.request('GET', '/api/folders?path=', headers={'Cookie': f'zedair_session={token}'})
                resp = conn.getresponse()
                data = json.loads(resp.read().decode())
                self.assertEqual(resp.status, 200)
                src_entry = next(e for e in data['entries'] if e['name'] == 'Src')
                self.assertTrue(src_entry['directory'])
                covers_calls = [c for c in rows_spy.call_args_list if 'FROM covers' in str(c.args[0])]
                self.assertEqual(len(covers_calls), 1)
                conn.close()
        finally:
            srv.shutdown()
            srv.server_close()
            th.join()

    def test_vpn_negative_geo_cache_reels_sql_tree_and_bin_cache(self):
        vpn._GEO_CACHE.clear()
        status_path = self.desk.state / 'vpn-status-test.json'
        self.desk.config['vpn_status_file'] = str(status_path)
        status_path.write_text(json.dumps({'state': 'connected', 'profile_id': 'p1', 'connected_at': 12345.0}))
        try:
            with patch('vpn._http_json', side_effect=TimeoutError('offline')) as geo_mock:
                first = vpn.lookup_geo(self.desk)
                second = vpn.lookup_geo(self.desk)
                self.assertIn('error', first)
                self.assertEqual(first, second)
                self.assertEqual(geo_mock.call_count, 3)  # 3 providers once; second call hits negative cache!
        finally:
            vpn._GEO_CACHE.clear()

        img = self.desk.root / 'Gallery/Sub/pic.png'
        img.parent.mkdir(parents=True, exist_ok=True)
        img.write_bytes(b'\x89PNG\r\n\x1a\n' + b'0' * 128)
        reels.reindex(self.desk)
        with patch('os.walk', side_effect=AssertionError('folder_tree should query sqlite without os.walk')):
            tree = reels.folder_tree(self.desk)
            self.assertIn('Gallery/Sub', [f['path'] for f in tree['folders']])

        maintenance._BIN_CACHE.clear()
        fake_res = type('R', (), {'returncode': 0, 'stdout': 'ffmpeg version 7.0\n', 'stderr': ''})()
        try:
            with patch('maintenance.shutil.which', return_value='/usr/bin/ffmpeg'), \
                 patch('maintenance.subprocess.run', return_value=fake_res) as run_mock:
                v1 = maintenance._tool_version('ffmpeg', ['-version'])
                v2 = maintenance._tool_version('ffmpeg', ['-version'])
                self.assertEqual(v1['version'], 'ffmpeg version 7.0')
                self.assertEqual(v1, v2)
                self.assertEqual(run_mock.call_count, 1)
        finally:
            maintenance._BIN_CACHE.clear()

    def test_handler_gzip_compression_and_cache_lock_isolation(self):
        with patch('server.validate_url'):
            for i in range(15):
                self.create_job(f'https://gzip.example.com/item/{i}')

        srv = Server(('127.0.0.1', 0), Handler)
        srv.desk = self.desk
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            self.desk.write('INSERT INTO admin VALUES (1,?,?)', ('admin', 'unused'))
            token, _ = self.desk.new_session()

            conn = http.client.HTTPConnection('127.0.0.1', srv.server_port, timeout=5)
            conn.request('GET', '/api/state', headers={'Cookie': f'zedair_session={token}', 'Accept-Encoding': 'gzip, deflate'})
            resp = conn.getresponse()
            body = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader('Content-Encoding'), 'gzip')
            decoded = json.loads(gzip.decompress(body).decode())
            self.assertEqual(len(decoded['jobs']), 15)
            conn.close()

            conn2 = http.client.HTTPConnection('127.0.0.1', srv.server_port, timeout=5)
            conn2.request('GET', '/api/state', headers={'Cookie': f'zedair_session={token}', 'Accept-Encoding': 'identity'})
            resp2 = conn2.getresponse()
            body2 = resp2.read()
            self.assertEqual(resp2.status, 200)
            self.assertIsNone(resp2.getheader('Content-Encoding'))
            decoded2 = json.loads(body2.decode())
            self.assertEqual(len(decoded2['jobs']), 15)
            conn2.close()
        finally:
            srv.shutdown()
            srv.server_close()
            th.join()

        # inspect_cache / clear_cache must not hold desk.lock during stage directory scans.
        stage = self.desk.root / '.incomplete' / 'abcdef123456'
        stage.mkdir(parents=True, exist_ok=True)
        sample = stage / 'part.bin'
        sample.write_bytes(b'abc123')
        entered = threading.Event()
        release = threading.Event()
        orig_stat = Path.stat

        def slow_stat(path_obj, *args, **kwargs):
            if path_obj.name == 'part.bin' and not entered.is_set():
                entered.set()
                release.wait(timeout=4.0)
            return orig_stat(path_obj, *args, **kwargs)

        with patch.object(Path, 'stat', slow_stat):
            t = threading.Thread(target=lambda: maintenance.inspect_cache(self.desk), daemon=True)
            t.start()
            try:
                self.assertTrue(entered.wait(timeout=2.0))
                acq = self.desk.lock.acquire(blocking=False)
                self.assertTrue(acq, 'desk.lock was held across inspect_cache stat scan!')
                if acq:
                    self.desk.lock.release()
            finally:
                release.set()
                t.join(timeout=3.0)

        self.assertIn('id,', self.desk._snapshot_job_cols)
        self.assertNotIn('last_error', self.desk._snapshot_job_cols)
