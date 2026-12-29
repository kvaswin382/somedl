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
import maintenance
import platforms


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
