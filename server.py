#!/usr/bin/env python3
"""ZDL — Self-hosted media downloader & LAN storage server."""
import argparse
import gzip
import importlib.metadata
import base64
import random
import collections
import hashlib
import hmac
import http.cookies
import logging
import json
import mimetypes
import math
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import stat as stat_mode
import ssl
import subprocess
import sys
import threading
import time
import queue
import datetime
import engine_settings
import instagram_policy
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from media import build_command, engine_for, validate_url, normalize_url, url_key
import platforms
import profiles
from systemstats import SystemStats
from publishing import publish, MEDIA
from speedcheck import SpeedTest, history_csv

HERE = Path(__file__).resolve().parent
DAYS = 35
DEFAULTS = {'media_kib': 0, 'torrent_down_kib': 0, 'torrent_up_kib': 256,
            'seed_ratio': 0.0, 'reserve_gib': 5, 'playlist_limit': 100, 'retry_count': 3,
            'hold': False, **engine_settings.DEFAULTS}
QUALITY = ('best', '4320', '2160', '1080', '720', '480', 'audio')
COOKIE_SLOTS = tuple(platforms.DEFAULTS)
ACTIVE = ('queued', 'running', 'retry', 'blocked', 'paused')


PREVIEW_MIME={'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.webp':'image/webp',
    '.gif':'image/gif','.avif':'image/avif','.bmp':'image/bmp',
    '.mp4':'video/mp4','.m4v':'video/mp4','.webm':'video/webm','.ogv':'video/ogg',
    '.mov':'video/quicktime','.mkv':'video/x-matroska',
    '.mp3':'audio/mpeg','.m4a':'audio/mp4','.ogg':'audio/ogg','.opus':'audio/ogg','.wav':'audio/wav','.flac':'audio/flac'}

def progress_number(value):
    """Only finite, nonnegative numeric counters/rates can support an ETA."""
    if isinstance(value,bool) or not isinstance(value,(int,float)) or value<0:return None
    try:return value if math.isfinite(value) else None
    except OverflowError:return None


def update_transfer_progress(live,info,stamp):
    done=progress_number(info.get('downloaded_bytes'))
    if done is None:return
    exact=progress_number(info.get('total_bytes')) or 0
    total=exact or progress_number(info.get('total_bytes_estimate')) or 0
    speed=progress_number(info.get('speed')) or 0
    # Some engines emit bytes but no rate. Derive it only between samples of
    # this same file; never count an existing resumed partial as newly received.
    previous=live.get('bytes',0);elapsed=stamp-live.get('progress_at',stamp)
    if info.get('speed') is None and live.get('progress_file')==info.get('filename') and 'progress_at' in live and elapsed>=.25 and done>=previous:
        speed=(done-previous)/elapsed
    finished=info.get('status')=='finished' or bool(exact and done>=exact)
    remaining=total-done
    seconds=remaining/speed if total and remaining>0 and speed>0 and not finished else None
    if seconds is not None and not math.isfinite(seconds):seconds=None
    live.update(progress=99.9 if finished else min(99.9,done/total*100) if total else 0,
                progress_unknown=(not finished and not total),
                bytes=done,total_bytes=total,speed=0 if finished else speed,eta=seconds,
                eta_estimated=not bool(exact),progress_at=stamp,progress_file=info.get('filename'),
                transfer_state='finishing' if finished else 'downloading',
                detail='Merging / finishing' if finished else 'Downloading')


def preview_type(suffix):
    mime=PREVIEW_MIME.get(suffix.lower(),'')
    return mime.split('/')[0] if mime else ''

def parse_range(header,size):
    if header is None:return 0,size-1
    match=re.fullmatch(r'bytes=(\d*)-(\d*)',header.strip())
    if not match or size==0 or not any(match.groups()):raise ValueError('Invalid range')
    first,last=match.groups()
    if not first:
        count=int(last)
        if count<=0:raise ValueError('Invalid suffix range')
        return max(0,size-count),size-1
    start=int(first);end=min(int(last),size-1) if last else size-1
    if start>=size or end<start:raise ValueError('Range outside file')
    return start,end


class APIError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def now():
    return time.time()


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    value = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return salt + ':' + value


def password_ok(password, saved):
    return hmac.compare_digest(password_hash(password, saved.split(':')[0]), saved)


def safe_relative(raw):
    if not isinstance(raw, str) or len(raw) > 1024:
        raise APIError('Folder path is too long')
    raw = raw.strip().replace('\\', '/')
    if raw in ('', '.'):
        return ''
    parts = raw.split('/')
    reserved = re.compile(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', re.I)
    for part in parts:
        if not part or part in ('.', '..') or part.startswith('.') or part.endswith((' ', '.')) or len(part.encode()) > 150:
            raise APIError('Use normal folder names without hidden, empty or parent-directory segments')
        if re.search(r'[\x00-\x1f<>:"|?*]', part) or reserved.match(part):
            raise APIError('This name is not compatible with Windows/exFAT')
    return '/'.join(parts)


class Transmission:
    def __init__(self, config):
        self.url = config.get('rpc_url', 'http://127.0.0.1:9092/transmission/rpc')
        self.auth = base64.b64encode((config.get('rpc_user', 'zedair') + ':' + config.get('rpc_password', '')).encode()).decode()
        self.sid = ''
        self.lock = threading.RLock()

    def call(self, method, arguments=None):
        with self.lock:
            for _ in range(2):
                req = urllib.request.Request(self.url, json.dumps({'method': method, 'arguments': arguments or {}}).encode(),
                      {'Content-Type': 'application/json', 'Authorization': 'Basic ' + self.auth,
                       'X-Transmission-Session-Id': self.sid})
                try:
                    with urllib.request.urlopen(req, timeout=5) as response:
                        data = json.load(response)
                    if data.get('result') != 'success':
                        raise APIError('Torrent engine: ' + str(data.get('result', 'unknown response')), 502)
                    return data.get('arguments', {})
                except urllib.error.HTTPError as exc:
                    if exc.code == 409:
                        self.sid = exc.headers.get('X-Transmission-Session-Id', '')
                        continue
                    raise APIError('Torrent engine rejected the request. Check its service and credentials.', 503)
                except (OSError, ValueError):
                    raise APIError('Torrent engine is offline. Check zedair-transmission on the host.', 503)
            raise APIError('Torrent engine session handshake failed', 503)


class Desk:
    def __init__(self, config):
        self.config = config
        self.state = Path(config['state']).resolve()
        self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        import storage_drives
        self.drives_list = storage_drives.normalize_drives(config)
        self.drives_map = {d.id: d for d in self.drives_list}
        self.mount = self.drives_list[0].mount
        self.root = self.drives_list[0].root
        self.lock = threading.RLock()
        self.queue_resource_notice=''
        self.db = sqlite3.connect(self.state / 'desk.sqlite3', check_same_thread=False, timeout=15.0)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=NORMAL;
            PRAGMA temp_store=MEMORY;
            PRAGMA cache_size=-8192;
            PRAGMA busy_timeout=5000;
            CREATE TABLE IF NOT EXISTS admin(id INTEGER PRIMARY KEY CHECK(id=1), username TEXT, password TEXT);
            CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, csrf TEXT, expires REAL);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, url TEXT, kind TEXT, folder TEXT, name TEXT, subdir TEXT,
                quality TEXT, playlist INTEGER, subtitles INTEGER, cookie_profile TEXT,
                status TEXT, attempts INTEGER DEFAULT 0, next_try REAL DEFAULT 0,
                created REAL, updated REAL, progress REAL DEFAULT 0, detail TEXT DEFAULT '',
                last_error TEXT DEFAULT '', position REAL);
        ''')
        columns = {r[1] for r in self.db.execute('PRAGMA table_info(jobs)')}
        for key, definition in {'queue_lane':"TEXT DEFAULT 'base'",'restart_pending':'INTEGER DEFAULT 0','retry_base':'INTEGER DEFAULT 0','remote':"TEXT DEFAULT ''", 'remote_path':"TEXT DEFAULT ''", 'container':"TEXT DEFAULT 'auto'", 'layout':'INTEGER DEFAULT 1', 'phase':"TEXT DEFAULT 'download'", 'error_kind':"TEXT DEFAULT ''", 'profile_mode':"TEXT DEFAULT ''", 'profile_username':"TEXT DEFAULT ''", 'scroll_limit':'INTEGER DEFAULT 2000', 'items':'INTEGER DEFAULT 0', 'filename':"TEXT DEFAULT ''", 'images_only':'INTEGER DEFAULT 0', 'browser_fallback':'INTEGER DEFAULT 1', 'engine':"TEXT DEFAULT 'video'", 'browser_force':'INTEGER DEFAULT 0', 'remove_requested':'INTEGER DEFAULT 0'}.items():
            if key not in columns:
                self.db.execute('ALTER TABLE jobs ADD COLUMN '+key+' '+definition)
        # One-time migration: keep every job and its state; discard only grouping.
        if not self.db.execute("SELECT 1 FROM settings WHERE key='simple_queues_v249'").fetchone():
            for row in self.db.execute('SELECT id,url FROM jobs').fetchall():
                platform=platforms.platform_for(row['url'])
                self.db.execute('UPDATE jobs SET queue_lane=? WHERE id=?',(platform if platform in ('instagram','threads') else 'base',row['id']))
            if 'batch_id' in columns:
                self.db.execute('ALTER TABLE jobs DROP COLUMN batch_id')
            self.db.execute('DROP TABLE IF EXISTS batches')
            self.db.execute("INSERT INTO settings(key,value) VALUES('simple_queues_v249','true')")
        self.db.execute('CREATE TABLE IF NOT EXISTS published(job TEXT, source TEXT, target TEXT, signature TEXT, complete INTEGER, PRIMARY KEY(job,source))')
        self.db.execute('CREATE INDEX IF NOT EXISTS published_pending ON published(complete,job)')
        self.db.execute('CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status,position)')
        self.db.execute('CREATE TABLE IF NOT EXISTS file_dates(folder TEXT,name TEXT,size INTEGER,mtime_ns INTEGER,downloaded REAL,PRIMARY KEY(folder,name))')
        self.db.execute('CREATE TABLE IF NOT EXISTS covers(folder TEXT PRIMARY KEY,name TEXT)')
        import reels as reels_mod
        reels_mod.ensure_schema(self.db)
        import storage_drives
        storage_drives.ensure_schema(self.db)
        import vpn as vpn_mod
        vpn_mod.ensure_schema(self.db)
        if not self.db.execute("SELECT 1 FROM settings WHERE key='instagram_download_fix_v131'").fetchone():
            # v1.3's print-only profile command produced false counts and could leave
            # an empty job stuck in publication. Do not touch direct URLs or files.
            self.db.execute("""UPDATE jobs SET items=0,phase='download',progress=0,
                detail='Profile download fix applied. Resume/retry this job to download its media.'
                WHERE kind='instagram' AND profile_mode!='' AND NOT EXISTS
                (SELECT 1 FROM published p WHERE p.job=jobs.id AND p.complete=1)""")
            self.db.execute("INSERT INTO settings(key,value) VALUES('instagram_download_fix_v131','true')")
        self.db.execute("UPDATE jobs SET status='queued', detail='Recovering after service restart' WHERE status='running'")
        self.db.execute('DELETE FROM published WHERE job IN (SELECT id FROM jobs WHERE remove_requested=1)')
        self.db.execute('DELETE FROM jobs WHERE remove_requested=1')
        self.db.execute('CREATE TABLE IF NOT EXISTS usage(day TEXT,domain TEXT,bytes INTEGER DEFAULT 0,PRIMARY KEY(day,domain))')
        self.db.execute('CREATE TABLE IF NOT EXISTS usage_hourly(hour TEXT,domain TEXT,bytes INTEGER DEFAULT 0,PRIMARY KEY(hour,domain))')
        for table in ('usage','usage_hourly'):
            if 'uploaded' not in {r[1] for r in self.db.execute('PRAGMA table_info('+table+')')}:
                self.db.execute('ALTER TABLE '+table+' ADD COLUMN uploaded INTEGER DEFAULT 0')
        if not self.db.execute("SELECT 1 FROM settings WHERE key='usage_bucket_reconcile_v227'").fetchone():
            # Older installations may have daily totals from before hourly
            # accounting existed. Preserve those bytes as noon-UTC legacy buckets.
            legacy=self.db.execute('SELECT u.day,u.domain,u.bytes-coalesce(h.b,0),u.uploaded-coalesce(h.up,0) FROM usage u LEFT JOIN (SELECT substr(hour,1,10) day,domain,sum(bytes) b,sum(uploaded) up FROM usage_hourly GROUP BY day,domain) h ON u.day=h.day AND u.domain=h.domain').fetchall()
            for day,domain,down,up in legacy:
                if down>0 or up>0:self.db.execute('INSERT INTO usage_hourly VALUES(?,?,?,?) ON CONFLICT(hour,domain) DO UPDATE SET bytes=bytes+excluded.bytes,uploaded=uploaded+excluded.uploaded',(day+'T12',domain,max(0,down),max(0,up)))
            self.db.execute("INSERT INTO settings VALUES('usage_bucket_reconcile_v227','true')")
        self.db.execute('CREATE TABLE IF NOT EXISTS backups(remote TEXT,path TEXT,created REAL,owner TEXT,PRIMARY KEY(remote,path))')
        self.db.execute('CREATE INDEX IF NOT EXISTS jobs_active_list ON jobs(remove_requested,status,position,created)')
        self.db.execute('CREATE INDEX IF NOT EXISTS jobs_queue_sched ON jobs(status,next_try,position)')
        self.db.execute('CREATE INDEX IF NOT EXISTS jobs_position ON jobs(position)')
        self.db.execute('CREATE INDEX IF NOT EXISTS jobs_lane_status ON jobs(remove_requested,queue_lane,status)')
        self.db.execute('CREATE INDEX IF NOT EXISTS usage_hourly_hour ON usage_hourly(hour)')
        self.db.commit()
        snap_cols = ','.join(r[1] for r in self.db.execute('PRAGMA table_info(jobs)') if r[1] != 'last_error') or '*'
        self._snapshot_job_cols = snap_cols
        self._snapshot_job_sql = (
            'SELECT ' + snap_cols +
            " FROM jobs WHERE remove_requested=0 ORDER BY CASE WHEN status='running' THEN 0 WHEN status IN ('queued','retry','blocked','paused') THEN 1 ELSE 2 END, CASE WHEN status IN ('queued','retry','blocked','paused') THEN position ELSE -created END LIMIT 10000"
        )
        import activities
        activities.initialize(self)
        if self.get_setting('reboot_restore_hold') is not None:
            self.set_setting('hold',self.get_setting('reboot_restore_hold'))
            self.write("DELETE FROM settings WHERE key IN ('reboot_restore_hold','reboot_requested_at')")
        if self.get_setting('telegram_errors') is None:
            # Claude enabled error notices through a configured token/recipient;
            # retain that choice while giving new installations an explicit switch.
            enabled=bool(self.get_setting('telegram_bot_token','') and (self.get_setting('telegram_chat_id','') or self.get_setting('telegram_admin_id','')))
            self.set_setting('telegram_errors',enabled)
        self.engine_versions={}
        for package in ('yt-dlp','gallery-dl','playwright'):
            try:self.engine_versions[package]=importlib.metadata.version(package)
            except importlib.metadata.PackageNotFoundError:self.engine_versions[package]='Not installed'
        self.file_lock = threading.RLock()
        self.torrent_confirmations = {}
        self.stop = threading.Event()
        self.current = None
        self.process = None
        self.processes = {}
        self.workers = {}
        self.notices = queue.Queue(maxsize=20)
        self.critical_notices = queue.Queue(maxsize=10)
        self.usage_pending = {}
        self.upload_pending = {}
        self.usage_flushed = now()
        self.live = {}
        self.torrents = []
        self.torrent_error = 'Connecting to torrent engine…'
        self.started = now()
        self.failures = collections.defaultdict(collections.deque)
        self.rpc = Transmission(config)
        self.threads = []
        self.speedtest = SpeedTest(self)
        self.systemstats = SystemStats()
        from activities import Tasks
        from remotes import Remotes
        self.tasks=Tasks(self);self.remotes=Remotes(self)
        from remote_serve import RemoteServers
        self.remote_servers=RemoteServers(self)


    def rows(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def write(self, sql, args=()):
        with self.lock:
            self.db.execute(sql, args)
            self.db.commit()

    def all_settings(self):
        rows = self.rows('SELECT key, value FROM settings')
        return {r['key']: json.loads(r['value']) for r in rows}

    def get_setting(self, key, fallback=None):
        rows = self.rows('SELECT value FROM settings WHERE key=?', (key,))
        return json.loads(rows[0]['value']) if rows else fallback

    def set_setting(self, key, value):
        self.write('INSERT OR REPLACE INTO settings VALUES (?,?)', (key, json.dumps(value)))

    def settings(self):
        saved = self.all_settings()
        values={k: saved.get(k, v) for k, v in DEFAULTS.items()}
        values['simultaneous_downloads']=max(1,min(engine_settings.RANGES['simultaneous_downloads'][1],int(values['simultaneous_downloads'])))
        return values

    def platform_settings(self):
        return platforms.preferences(self.get_setting('platforms', {}))

    def resolve_drive(self, drive_id=None):
        import storage_drives
        return storage_drives.resolve_drive(self, drive_id)

    def find_drive_for_path(self, path):
        import storage_drives
        return storage_drives.find_drive_for_path(self, path)

    def ready_roots(self, drive_filter=''):
        import storage_drives
        summary = storage_drives.all_status(self, reserve=False)
        return [
            (d['id'], d['label'], Path(d['root']))
            for d in summary['drives']
            if d['ready'] and (not drive_filter or d['id'] == drive_filter)
        ]

    def staging(self, jid, drive=None):
        if not re.fullmatch('[a-f0-9]{12}', jid):
            raise APIError('Invalid job identifier')
        spec = self.resolve_drive(drive)
        if not self.storage(drive=spec.id)['writable']:
            raise APIError(self.storage(drive=spec.id)['reason'])
        base = spec.root / '.incomplete'
        path = base / jid
        if base.is_symlink() or path.is_symlink():
            raise APIError('Partial download folder must not be a symbolic link')
        path.mkdir(parents=True, exist_ok=True)
        return path

    def delete_file(self, data):
        from storage_tools import delete_batch
        return delete_batch(self,{'confirm':data.get('confirm'),'drive':data.get('drive',''),'files':[{'drive':data.get('drive',''),'path':data.get('path',''),'stamp':data.get('stamp')}]})

    def storage(self, reserve=True, drive=None):
        import storage_drives
        if drive is not None and drive != '':
            return storage_drives.drive_status(self, drive_id=drive, reserve=reserve)
        return storage_drives.aggregate_storage_summary(self, reserve=reserve)

    def destination(self, relative='', create=False, check=True, reserve=True, drive=None):
        spec = self.resolve_drive(drive)
        if check:
            status = self.storage(reserve=reserve, drive=spec.id)
            ok = status.get('writable', status['ready']) if reserve else status['ready']
            if not ok:
                raise APIError(status['reason'] or 'External Storage is unavailable', 409)
        relative = safe_relative(relative)
        path = spec.root / relative
        resolved = path.resolve()
        if not resolved.is_relative_to(spec.root.resolve()):
            raise APIError('Folder is outside External Storage', 403)
        current = spec.root
        for part in relative.split('/') if relative else []:
            current /= part
            if current.is_symlink():
                raise APIError('Symbolic links are not allowed', 403)
        if create:
            path.mkdir(parents=True, exist_ok=True)
        return path

    def job(self, jid):
        rows = self.rows('SELECT * FROM jobs WHERE id=?', (jid,))
        if not rows:
            raise APIError('Download not found', 404)
        return rows[0]

    def update_job(self, jid, **fields):
        if 'status' in fields:
            import activities
            with self.lock:
                row = self.db.execute('SELECT name,url,folder,subdir FROM jobs WHERE id=?', (jid,)).fetchone()
            title = (row['name'] or row['url']) if row else jid
            url = row['url'] if row else ''
            dest = '/'.join(p for p in ((row['folder'] if row else ''), (row['subdir'] if row else '')) if p) or 'Root'
            head = ' · '.join(p for p in (title, f'Folder: {dest}' if row else '', str(fields.get('detail') or '')) if p)
            parts = [head]
            if fields.get('last_error'):
                parts.append(str(fields['last_error'])[:900])
            if url:
                parts.append('URL: ' + url)
            activities.record(self, 'download ' + fields['status'], '\n'.join(parts), job=jid, category='errors' if fields['status'] == 'error' else 'downloads')
        fields['updated'] = now()
        with self.lock:
            self.db.execute('UPDATE jobs SET ' + ','.join(k + '=?' for k in fields) + ' WHERE id=?', (*fields.values(), jid))
            self.db.commit()

    def next_position(self):
        return max(now(),self.db.execute("SELECT coalesce(max(position),0)+1 FROM jobs").fetchone()[0])

    def add_jobs(self, data, include_jobs=False):
        from url_input import clean
        original=data.get('urls',[])
        if isinstance(original,list) and len(original)>500:raise APIError('Paste at most 500 URLs')
        urls = clean(original)
        raw_count=len(original) if isinstance(original,list) else len(urls)
        if not isinstance(urls, list) or not 1 <= len(urls) <= 500:
            raise APIError('Paste between 1 and 500 URLs')
        remote=data.get('remote','');remote_path=data.get('remote_path','')
        if remote:
            self.remotes.target(remote,remote_path)
            if data.get('playlist'):raise APIError('Submit individual URLs for direct-to-remote downloads')
        quality = data.get('quality', 'best')
        if quality not in (*QUALITY, 'platform'):
            raise APIError('Unknown quality preset')
        container = data.get('container','mp4')
        if container not in ('platform','auto','mp4'):
            raise APIError('Choose automatic format or MP4 only')
        cookie = data.get('cookie_profile', 'auto')
        if cookie not in (*COOKIE_SLOTS, 'auto', 'none'):
            raise APIError('Unknown cookie profile')
        folder = safe_relative(data.get('folder', ''))
        req_drive = str(data.get('drive') or '').strip()
        if req_drive in ('', 'auto'):
            req_drive = ''
        else:
            req_drive = self.resolve_drive(req_drive).id
        name = safe_relative(data.get('name', ''))
        custom = safe_relative(data.get('filename', '').strip())
        if '/' in custom or len(custom.encode())>110:raise APIError('Use a filename of at most 110 bytes, without folders')
        if '/' in name or len(name) > 80:
            raise APIError('Use one short display label')
        # Validate the whole batch before recording any work. Queuing while unplugged is allowed.
        clean = []
        for url in urls:
            if not isinstance(url,str):raise APIError('Each download link must be text')
            url = normalize_url(url.strip())
            validate_url(url, dns=False)
            kind = engine_for(url)
            if kind == 'instagram' and not re.search(r'/(p|reel|reels|tv)/[^/]+', urllib.parse.urlsplit(url).path):
                raise APIError('Instagram requires a direct post, carousel or reel URL')
            if kind == 'threads' and not re.search(r'/(post|t|share)/[\w-]+', urllib.parse.urlsplit(url).path):
                raise APIError('Threads requires a direct post URL')
            if not self.platform_settings()[platforms.platform_for(url)]['enabled']:
                raise APIError('This platform is disabled in Settings')
            safe_relative(platforms.platform_folder(url,self.platform_settings()))
            clean.append((url, kind))
        import folder_rules
        result = []
        created_jobs = []
        destinations = []
        plat_map = self.platform_settings()
        rules_list = folder_rules.list_rules(self)
        with self.lock:
            existing={url_key(r['url']) for r in self.rows("SELECT url FROM jobs WHERE remove_requested=0 AND status!='cancelled'")}
            pending=[]
            for url,kind in clean:
                key=url_key(url)
                if key in existing:continue
                existing.add(key);pending.append((url,kind))
            current_total = self.db.execute('SELECT count(*) FROM jobs WHERE remove_requested=0').fetchone()[0]
            if current_total + len(pending) > 10000:
                raise APIError('History is full (10,000 jobs). Clear finished history first.')
            pos_base = self.next_position()
            stamp = now()
            insert_rows = []
            allow_browser_fb = int(data.get('browser_fallback', True) is True)
            for idx, (url, kind) in enumerate(pending):
                jid = secrets.token_hex(6)
                plat_key = platforms.platform_for(url)
                prefs = plat_map[plat_key]
                preset = folder_rules.resolve_preset(self, url, safe_relative, _rules=rules_list, _platforms=plat_map)
                subdir = '' if folder or data.get('folder_selected') is True else (
                    preset['folder'] if preset['has_preset'] else (prefs['folder'] or (urllib.parse.urlsplit(url).hostname or 'Other').lower().removeprefix('www.'))
                )
                job_drive = req_drive
                if not job_drive and not folder and data.get('folder_selected') is not True and preset.get('drive'):
                    try:
                        job_drive = self.resolve_drive(preset['drive']).id
                    except APIError:
                        job_drive = ''
                dest_rel = folder or subdir or 'Root'
                if dest_rel not in destinations:
                    destinations.append(dest_rel)
                selected_quality = prefs.get('quality', 'best') if quality == 'platform' else quality
                selected_container = prefs.get('container', 'auto') if container == 'platform' else container
                lane = kind if kind in ('instagram', 'threads') else 'base'
                pl_flag = int(bool(data.get('playlist') or (quality == 'platform' and prefs.get('playlist'))))
                sub_flag = int(bool(data.get('subtitles') or (quality == 'platform' and prefs.get('subtitles'))))
                pos = pos_base + idx
                job_name = name or urllib.parse.urlsplit(url).hostname
                insert_rows.append((
                    jid, url, kind, folder, job_name, subdir, selected_quality,
                    pl_flag, sub_flag, cookie, 'queued', stamp, stamp, pos, 2,
                    lane, selected_container, custom, allow_browser_fb, job_drive, remote, remote_path,
                ))
                result.append(jid)
                created_jobs.append({
                    'id': jid, 'url': url, 'kind': kind, 'folder': folder, 'name': job_name, 'subdir': subdir,
                    'quality': selected_quality, 'playlist': pl_flag, 'subtitles': sub_flag,
                    'cookie_profile': cookie, 'status': 'queued', 'attempts': 0, 'next_try': 0.0,
                    'created': stamp, 'updated': stamp, 'progress': 0.0, 'detail': '', 'position': pos,
                    'queue_lane': lane, 'restart_pending': 0, 'retry_base': 0, 'remote': remote,
                    'remote_path': remote_path, 'container': selected_container, 'layout': 2,
                    'phase': 'download', 'error_kind': '', 'profile_mode': '', 'profile_username': '',
                    'scroll_limit': 2000, 'items': 0, 'filename': custom, 'images_only': 0,
                    'browser_fallback': allow_browser_fb, 'engine': 'video', 'browser_force': 0,
                    'remove_requested': 0, 'drive': job_drive, 'resolved_drive': '',
                })
            if insert_rows:
                self.db.executemany(
                    '''INSERT INTO jobs(
                        id,url,kind,folder,name,subdir,quality,playlist,subtitles,cookie_profile,
                        status,created,updated,position,layout,queue_lane,container,filename,
                        browser_fallback,drive,remote,remote_path
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    insert_rows,
                )
                self.db.commit()
        dest_label = ('External Storage/' + (destinations[0] if len(destinations) == 1 else f'{len(destinations)} preset folders')) if not remote and destinations else ''
        out = {'ids': result, 'skipped': max(len(urls), raw_count) - len(result)}
        if include_jobs:
            out['jobs'] = created_jobs
        if dest_label:
            out['destination'] = dest_label
        return out

    def add_profile(self, data):
        platform=data.get('platform')
        username,url=profiles.profile_target(platform,data.get('profile',''))
        mode=data.get('mode','everything')
        if mode=='images':
            if platform!='instagram':raise APIError('Images only is available for Instagram')
            mode='everything';data={**data,'images_only':True}
        if mode not in (*profiles.MODES,'avatar') or (mode=='avatar' and platform!='instagram'):raise APIError('Choose a supported profile mode')
        images_only=data.get('images_only',False) is True
        if images_only and (platform!='instagram' or mode=='reels'):raise APIError('Images only is available for Instagram posts or everything')
        limit=data.get('scroll_limit',2000)
        if type(limit) is not int or not 10<=limit<=10000:raise APIError('Scroll limit must be between 10 and 10,000')
        if not self.platform_settings()[platform]['enabled']:raise APIError('Enable this platform in Settings first')
        if not platforms.cookie_status(self.state,platform)['usable']:raise APIError('Add a usable '+platform+' session in Settings → Platforms first')
        if platform=='facebook' and not profiles.browser_ready():raise APIError('Install the optional collector on the host: sudo bash /opt/zedair/install-facebook.sh')
        folder=safe_relative(data.get('folder',''))
        req_drive=str(data.get('drive') or '').strip()
        req_drive='' if req_drive in ('','auto') else self.resolve_drive(req_drive).id
        subdir='' if folder else safe_relative(('Instagram' if platform=='instagram' else 'Facebook')+'/'+username)
        with self.lock:
            if self.db.execute("SELECT id FROM jobs WHERE url=? AND profile_mode=? AND images_only=? AND remove_requested=0 AND status IN ('queued','running','retry','paused','blocked')",(url,mode,int(images_only))).fetchone():
                raise APIError('This profile and selection are already in the queue')
            if self.db.execute('SELECT count(*) FROM jobs').fetchone()[0]>=10000:raise APIError('History is full. Clear finished jobs first.')
            jid=secrets.token_hex(6)
            stamp=now()
            lane='instagram' if platform=='instagram' else 'base'
            self.db.execute("""INSERT INTO jobs(id,url,kind,folder,name,subdir,quality,playlist,subtitles,cookie_profile,status,created,updated,position,layout,profile_mode,profile_username,scroll_limit,images_only,queue_lane,drive)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,2,?,?,?,?,?,?)""",(jid,url,engine_for(url),folder,platform.title()+' / '+username,subdir,'best',0,0,platform,'queued',stamp,stamp,self.next_position(),mode,username,limit,int(images_only),lane,req_drive))
            self.db.commit()
        return {'id':jid,'destination':'/'.join(x for x in ('External Storage',folder,subdir) if x)}

    def cookie_for(self, job):
        slot = job['cookie_profile']
        if slot == 'none':
            return None
        if slot == 'auto':
            slot = platforms.platform_for(job['url'])
        path = self.state / ('cookies-' + slot + '.txt')
        return path if path.exists() else None

    def clean_metadata(self, stage, drive=None):
        try:
            d_id = self.find_drive_for_path(stage).id if (not drive and self.find_drive_for_path(stage)) else drive
            if not self.storage(reserve=False, drive=d_id)['ready'] or stage.is_symlink():
                return
            for item in stage.glob('*.json'):
                if item.is_file() and not item.is_symlink() and not item.name.startswith('.'):
                    item.unlink()
            if not any(stage.iterdir()):
                stage.rmdir()
        except OSError:
            pass  # Publication has completed; optional metadata cleanup must not change its status.

    def stop_process(self, jid=None):
        with self.lock:
            targets=[self.processes[jid]] if jid in self.processes else [] if jid else list(self.processes.values())
            if jid is None and self.process and self.process not in targets:targets.append(self.process)
        for process in targets:
            if process.poll() is not None:continue
            try:
                os.killpg(process.pid,signal.SIGTERM)
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=3)
                except ProcessLookupError:pass
            except ProcessLookupError:pass

    def queue_scope(self,data):
        lane=data.get('lane')
        if lane is None or lane=='all':return '',()
        if lane not in ('base','instagram','threads'):raise APIError('Unknown queue')
        return ' AND queue_lane=?',(lane,)

    def _batch_queue_op(self, rows, op, summary_label='queue'):
        if not rows:
            return
        import activities
        ts = now()
        all_ids = [r['id'] for r in rows]
        with self.lock:
            if op == 'pause':
                for i in range(0, len(all_ids), 500):
                    chunk = all_ids[i:i + 500]
                    ph = ','.join('?' for _ in chunk)
                    self.db.execute(f"UPDATE jobs SET status='paused',detail='Paused',updated=? WHERE id IN ({ph})", (ts, *chunk))
            elif op in ('resume', 'retry'):
                fresh_ids = [r['id'] for r in rows if op == 'retry' and r.get('status') in ('error', 'retry', 'cancelled')]
                plain_ids = [r['id'] for r in rows if not (op == 'retry' and r.get('status') in ('error', 'retry', 'cancelled'))]
                for i in range(0, len(fresh_ids), 500):
                    chunk = fresh_ids[i:i + 500]
                    ph = ','.join('?' for _ in chunk)
                    self.db.execute(
                        f"UPDATE jobs SET status='queued',retry_base=attempts,next_try=0,last_error='',error_kind='',detail='Fresh retry queued',restart_pending=1,phase='download',progress=0,items=0,layout=2,browser_force=0,updated=? WHERE id IN ({ph})",
                        (ts, *chunk),
                    )
                for i in range(0, len(plain_ids), 500):
                    chunk = plain_ids[i:i + 500]
                    ph = ','.join('?' for _ in chunk)
                    self.db.execute(
                        f"UPDATE jobs SET status='queued',retry_base=attempts,next_try=0,last_error='',error_kind='',detail='Waiting in queue',updated=? WHERE id IN ({ph})",
                        (ts, *chunk),
                    )
            elif op == 'first':
                pos = ts - 10**10
                for i in range(0, len(all_ids), 500):
                    chunk = all_ids[i:i + 500]
                    ph = ','.join('?' for _ in chunk)
                    self.db.execute(f'UPDATE jobs SET position=?,updated=? WHERE id IN ({ph})', (pos, ts, *chunk))
            elif op == 'remove':
                busy_set = set(self.workers) | set(self.processes)
                if self.current:
                    busy_set.add(self.current)
                deferred = [jid for jid in all_ids if jid in busy_set]
                direct = [jid for jid in all_ids if jid not in busy_set]
                for i in range(0, len(deferred), 500):
                    chunk = deferred[i:i + 500]
                    ph = ','.join('?' for _ in chunk)
                    self.db.execute(f"UPDATE jobs SET status='cancelled',remove_requested=1,detail='Removed from queue',updated=? WHERE id IN ({ph})", (ts, *chunk))
                for i in range(0, len(direct), 500):
                    chunk = direct[i:i + 500]
                    ph = ','.join('?' for _ in chunk)
                    self.db.execute(f'DELETE FROM published WHERE job IN ({ph})', tuple(chunk))
                    self.db.execute(f'DELETE FROM jobs WHERE id IN ({ph})', tuple(chunk))
            ev_status = 'paused' if op == 'pause' else 'queued' if op in ('resume', 'retry') else op
            activities.record(self, 'download ' + ev_status, f'{summary_label}: {len(all_ids)} entr{"y" if len(all_ids) == 1 else "ies"}', category='downloads')

    def queue_bulk_action(self, action, data):
        if action not in ('pause-all','pause-waiting','start-all','clear-waiting'):
            raise APIError('Unknown bulk queue action')
        if action=='clear-waiting' and data.get('confirm') is not True:
            raise APIError('Confirm clearing all waiting queue entries')
        statuses=('queued','blocked') if action in ('pause-waiting','clear-waiting') else ('running',) if action=='pause-all' else ('paused',) if action=='start-all' else ('queued','retry','blocked','paused')
        with self.lock:
            scope,params=self.queue_scope(data)
            placeholders=','.join('?' for _ in statuses)
            rows=self.rows(f'SELECT id,status FROM jobs WHERE remove_requested=0 AND status IN ({placeholders})'+(' AND attempts=0' if action in ('pause-waiting','clear-waiting') else '')+scope,(*statuses,*params))
            chosen=[];skipped=0
            for row in rows:
                if action=='start-all' and (row['id'] in self.workers or row['id'] in self.processes):
                    skipped+=1;continue
                chosen.append(row)
            op={'pause-all':'pause','pause-waiting':'pause','start-all':'resume','clear-waiting':'remove'}[action]
            self._batch_queue_op(chosen, op, summary_label=action)
        return {'ok':True,'count':len(chosen),'skipped':skipped,'held':self.get_setting('hold',False)}

    def selected_queue_action(self, data):
        action=data.get('action');ids=data.get('ids')
        eligible={'pause':('running','queued','retry','blocked'), 'start':('paused',),
                  'retry':('error','retry','cancelled'), 'first':('queued','retry','blocked','paused'),
                  'remove':('running','queued','retry','blocked','paused','error','done','cancelled')}
        if not isinstance(action,str) or action not in eligible:raise APIError('Unknown selected queue action')
        if not isinstance(ids,list) or not 1<=len(ids)<=500 or any(not isinstance(j,str) or not j or len(j)>100 for j in ids):
            raise APIError('Select between 1 and 500 queue entries')
        if action=='remove' and data.get('confirm') is not True:raise APIError('Confirm removing selected queue entries')
        unique_ids = list(dict.fromkeys(ids))
        chosen=[];skipped=0
        with self.lock:
            ph = ','.join('?' for _ in unique_ids)
            by_id = {r['id']: r for r in self.rows(f'SELECT id,status,remove_requested FROM jobs WHERE id IN ({ph})', tuple(unique_ids))}
            for jid in unique_ids:
                row = by_id.get(jid)
                if not row or row['remove_requested'] or row['status'] not in eligible[action]:
                    skipped+=1;continue
                if action in ('start','retry') and (jid in self.workers or jid in self.processes or jid==self.current):
                    skipped+=1;continue
                chosen.append(row)
            op = 'resume' if action == 'start' else action
            self._batch_queue_op(chosen, op, summary_label='selected ' + action)
        return {'ok':True,'count':len(chosen),'skipped':skipped,'held':self.get_setting('hold',False)}

    def job_action(self, jid, action):
        with self.lock:
            job = self.job(jid)
            fresh_retry=action=='retry' and job['status'] in ('error','retry','cancelled')
            if fresh_retry and (jid in self.workers or jid in self.processes):raise APIError('Previous worker is still stopping; retry shortly')
            if action=='remove':
                self.update_job(jid,status='cancelled',remove_requested=1,detail='Removed from queue')
                if jid not in self.workers and jid not in self.processes and self.current!=jid:
                    self.db.execute('DELETE FROM published WHERE job=?',(jid,))
                    self.db.execute('DELETE FROM jobs WHERE id=?',(jid,));self.db.commit()
                return
            if action in ('browser','refresh'):
                if job['status']=='running':raise APIError('Pause the download before changing its engine')
                if job['kind'] not in ('video','threads') or job['profile_mode']:raise APIError('Browser retry is for individual video pages')
                self.update_job(jid,browser_fallback=1,browser_force=1)
                action='retry'
            if action in ('pause', 'cancel'):
                self.update_job(jid, status='paused' if action == 'pause' else 'cancelled', detail='Paused' if action == 'pause' else 'Cancelled; partial files kept')
                # The worker notices the new state and stops its complete process group.
            elif action in ('resume', 'retry'):
                if job['status']=='done':raise APIError('This download is complete. Remove its queue entry before adding the URL again.')
                if job['status'] == 'running':
                    raise APIError('This download is already running')
                reset={'restart_pending':1,'phase':'download','progress':0,'items':0,'layout':2,'browser_force':0} if fresh_retry else {}
                self.update_job(jid, status='queued', retry_base=job['attempts'], next_try=0, last_error='', error_kind='', detail='Fresh retry queued' if fresh_retry else 'Waiting in queue',**reset)
            elif action == 'first':
                self.update_job(jid, position=now() - 10**10)
            else:
                raise APIError('Unknown queue action')

    def consume(self, pipe, jid):
        tail = collections.deque(maxlen=24)
        for raw in iter(lambda: pipe.readline(65536), b''):
            line = platforms.redact(raw.decode('utf-8', 'replace').strip(), self.state)
            try:
                import job_logs
                job_logs.append(self.state,jid,line)
            except (OSError,ValueError) as exc:
                if not self.live.setdefault(jid,{}).get('log_warning'):
                    self.live[jid]['log_warning']=True
                    print('Download diagnostic log unavailable:',jid,type(exc).__name__,flush=True)
            line = line[:3000]
            if not line:
                continue
            live = self.live.setdefault(jid, {})
            live['activity']=time.monotonic()
            if re.search(r'(?i)(^ERROR:|error opening|invalid argument|unable to|could not write|not supported in container)',line):
                live['diagnostic_errors']=(live.get('diagnostic_errors',[])+[line])[-8:]
            if line.startswith('ZEDENGINE '):
                engine=line[10:].strip()
                if engine in ('video','page','browser','direct','gallery','rapidapi'):
                    live.update(engine=engine,speed=0,eta=None,transfer_state='connecting');live.pop('progress_at',None)
                    for key in ('exact_bytes','counted_bytes','counted_file','zedprog_at','progress_unknown','bytes','total_bytes'):live.pop(key,None)
                    self.update_job(jid,engine=engine)
            elif line.startswith('ZEDOWNER '):
                owner=line[9:].strip()
                if re.fullmatch(r'[A-Za-z0-9_.]{1,30}',owner):live['owner']=owner
            elif line.startswith('ZEDBYTES '):
                try:
                    delta=int(line[9:])
                    live['exact_bytes']=True;self.record_usage(jid,delta)
                    stamp=time.monotonic()
                    # Derive transfer telemetry from metered wire bytes when an extractor/plugin omits ZEDPROG.
                    if delta>0 and stamp-live.get('zedprog_at',0)>2.5:
                        prev_at=live.get('progress_at',stamp);elapsed=max(0.25,stamp-prev_at)
                        live['bytes']=live.get('bytes',0)+delta
                        live.update(speed=delta/elapsed if 'progress_at' in live else 0,eta=None,
                                    progress_unknown=not live.get('total_bytes'),
                                    progress_at=stamp,transfer_state='downloading',detail='Downloading')
                except ValueError:pass
            elif line.startswith('ZEDITEMTOTAL '):
                try:self.write('UPDATE jobs SET items=? WHERE id=?',(max(0,int(line[13:])),jid))
                except ValueError:pass
            elif line.startswith('ZEDITEM '):
                self.write('UPDATE jobs SET items=items+1 WHERE id=?',(jid,))
                live['detail']='Profile media saved to staging; continuing…'
            elif line.startswith('ZEDPROFILE '):
                live['detail']=line[11:][:250]
                if live['detail'].startswith(('Copying original codecs','Converting GIF','Saved ')):
                    live.update(speed=0,eta=None,transfer_state='finishing')
                elif live['detail'].startswith(('Refreshing the original page','Server provided no strong resume','File identity or range changed')):
                    live.update(speed=0,eta=None,transfer_state='connecting');live.pop('progress_at',None)
                tail.append(live['detail']);live['log']='\n'.join(tail)[-8000:]
            elif line.startswith('ZEDPROG '):
                try:
                    info = json.loads(line[8:])
                    if not isinstance(info,dict):continue
                    done = progress_number(info.get('downloaded_bytes'))
                    if done is None:continue
                    if not live.get('exact_bytes'):
                        old=live.get('counted_bytes',0) if live.get('counted_file')==info.get('filename') else 0
                        self.record_usage(jid,max(0,done-old));live['counted_bytes']=done;live['counted_file']=info.get('filename')
                    live['zedprog_at']=time.monotonic()
                    update_transfer_progress(live,info,live['zedprog_at'])
                except (ValueError, TypeError):
                    pass
            elif line.startswith('ZEDTITLE '):
                live.update(name=line[9:][:240],speed=0,eta=None,transfer_state='connecting');live.pop('progress_at',None)
            else:
                # Fallback progress parsing for custom yt-dlp plugins/external downloaders emitting standard lines.
                pct_match=re.match(r'^\[download\]\s+(\d+(?:\.\d+)?)%',line)
                if pct_match:
                    pct=min(99.9,float(pct_match[1]))
                    live.update(progress=pct,progress_unknown=False,progress_at=time.monotonic(),
                                transfer_state='downloading',detail=line[:120])
                elif line.startswith(('[Merger]','[ExtractAudio]','[VideoRemuxer]','[Fixup')):
                    live.update(speed=0,eta=None,transfer_state='finishing',detail='Merging / finishing')
                tail.append(line)
                live['log'] = '\n'.join(tail)[-8000:]
                if 'warning' in line.lower():
                    live['warning'] = line[:400]
                live['detail'] = line[-250:]
        pipe.close()

    def prepare_fresh_retry(self,job):
        if not job.get('restart_pending'):return
        # This runs in the reserved worker, never in the web request. Only this
        # job's partial workspace is discarded; published SSD files stay intact.
        with self.file_lock:
            if not job.get('remote'):
                stage=self.staging(job['id'],drive=job.get('resolved_drive') or job.get('drive') or None)
                shutil.rmtree(stage);stage.mkdir(mode=0o700)
            with self.lock:
                self.db.execute('DELETE FROM published WHERE job=?',(job['id'],))
                self.db.commit()
                self.update_job(job['id'],restart_pending=0)
            self.live.pop(job['id'],None)

    def run_job(self, job):
        jid = job['id']
        instagram_session = None
        process = None
        try:
            with self.lock:
                job=self.job(jid)
                if job['status'] not in ('queued', 'retry', 'blocked'):
                    return
                self.current=jid
                attempt_num = job['attempts'] + 1
                self.update_job(jid, status='running', attempts=attempt_num, engine='video', detail='Connecting…')
            try:
                import job_logs
                job_logs.prune(self.state,self.live.keys())
                job_logs.append(self.state,jid,'--- Attempt '+str(attempt_num)+' ---')
            except (OSError,ValueError):
                pass
            validate_url(job['url'])
            self.prepare_fresh_retry(job)
            if job.get('remote'):
                from remote_download import run as remote_run
                self.live[jid]={}
                remote_run(self,job)
                return
            import storage_drives
            target_drive_id=job.get('resolved_drive') or ''
            if job.get('phase')=='publish' and target_drive_id:
                if not self.storage(reserve=False,drive=target_drive_id)['ready']:
                    raise APIError(self.storage(reserve=False,drive=target_drive_id)['reason'])
            else:
                if target_drive_id and self.storage(reserve=True,drive=target_drive_id)['writable']:
                    pass
                else:
                    picked=storage_drives.select_write_drive(self,preferred_id=job.get('drive'))
                    new_drive_id=picked['drive'].id
                    if target_drive_id and new_drive_id!=target_drive_id:
                        self.update_job(jid,resolved_drive=new_drive_id,restart_pending=1)
                        self.prepare_fresh_retry(self.job(jid))
                    elif new_drive_id!=target_drive_id:
                        self.update_job(jid,resolved_drive=new_drive_id)
                    if picked['failover']:
                        import activities
                        activities.record(self,'drive failover',f"{picked['from_reason']} → {picked['status']['label']}",job=jid,category='storage')
                    target_drive_id=new_drive_id
                    job=self.job(jid)
            relative = '/'.join(p for p in (job['folder'], job['subdir']) if p)
            output = self.destination(relative, create=True, drive=target_drive_id)
            dest = self.staging(jid, drive=target_drive_id) if job['layout']==2 else output
            if job['phase']=='publish' and job['layout']==2:
                publish(self, job, dest, output)
                self.update_job(jid,status='done',progress=100,detail='Saved to '+relative)
                self.clean_metadata(dest, drive=target_drive_id)
                return
            key = platforms.platform_for(job['url'])
            prefs = self.platform_settings()[key]
            settings = self.settings()
            rapidapi_first = (
                key == 'instagram'
                and not job.get('profile_mode')
                and settings.get('instagram_rapidapi_mode') == 'fallback'
                and bool(settings.get('instagram_rapidapi_keys', '').strip())
            )
            if key=='instagram' and prefs['require_cookies'] and not rapidapi_first:
                cookie = self.cookie_for(job)
                slot = job['cookie_profile'] if job['cookie_profile']!='auto' else key
                if not cookie or not platforms.cookie_status(self.state,slot)['usable']:
                    raise APIError('Instagram login required: add a valid sessionid in Settings → Platforms → Instagram')
            if job['cookie_profile']=='none':settings['auto_cookies']=False
            settings['platforms'] = self.platform_settings()
            cookie = self.cookie_for(job)
            if key in ('instagram','threads','facebook') and cookie:
                instagram_session = platforms.CookieSession(cookie,key)
                cookie = instagram_session.path
            command_job={**job,'kind':'video'} if job['kind']=='threads' else job
            args = build_command(command_job, dest, cookie, settings, self.state) if job.get('profile_mode') not in ('stories','highlights') else []
            if job.get('profile_mode') in ('stories','highlights'):
                spec=self.state/('profile-'+jid+'.json')
                spec.write_text(json.dumps({'url':job['url'],'mode':job['profile_mode'],'dest':str(dest),'cookie':str(cookie or ''),'quality':job.get('quality','best'),'settings':settings}));spec.chmod(0o600)
                args=[sys.executable,str(HERE/'instagram_story.py'),str(spec)]
            if job['kind'] in ('video','threads') and not job.get('profile_mode') and 'yt_dlp' in args:
                spec=self.state/('video-'+jid+'.json')
                spec.write_text(json.dumps({'args':args,'url':job['url'],'dest':str(dest),'state':str(self.state),'cookie':str(cookie or ''),'enabled':bool(job.get('browser_fallback',1)),'force':bool(job.get('browser_force')),'quality':job['quality'],'container':job.get('container','auto'),'filename':job.get('filename',''),'settings':settings}))
                spec.chmod(0o600)
                args=[sys.executable,str(Path(__file__).with_name('download_engine.py')),str(spec)]
            if key=='instagram' and job['layout']==2:
                spec=self.state/('instagram-'+jid+'.json')
                spec.write_text(json.dumps({'args':args,'url':job['url'],'dest':str(dest),'state':str(self.state),
                    'cookie':str(cookie or ''),'settings':settings,'enabled':bool(job.get('browser_fallback',1)),
                    'mode':job.get('profile_mode',''),'username':job.get('profile_username',''),
                    'quality':job['quality'],'container':job.get('container','mp4'),
                    'images_only':bool(job.get('images_only')),
                    'published':bool(self.rows('SELECT source FROM published WHERE job=? AND complete=1',(jid,)))}))
                spec.chmod(0o600)
                args=[sys.executable,str(HERE/'instagram_fallback.py'),str(spec)]
            env = dict(os.environ, TMPDIR=str(dest), XDG_CACHE_HOME=str(dest), PYTHONUNBUFFERED='1')
            self.current = jid
            self.live[jid] = {}
            with self.lock:
                # Recheck after preparation so a concurrent pause is respected.
                if self.job(jid)['status'] != 'running':
                    return
                process = subprocess.Popen(args, cwd=dest, env=env, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, start_new_session=True)
                self.processes[jid]=process;self.process=process
            reader = threading.Thread(target=self.consume, args=(process.stdout, jid), daemon=True)
            reader.start()
            started=time.monotonic()
            from worker_activity import WorkerActivity
            activity=WorkerActivity(dest,process.pid)
            while process.poll() is None:
                if self.stop.wait(1):
                    self.stop_process(jid)
                    self.update_job(jid, status='queued', detail='Waiting for service restart')
                    return
                fresh = self.job(jid)
                if fresh['status'] != 'running':
                    self.stop_process(jid)
                    return
                if activity.stalled(self.live.get(jid,{}).get('activity',started)):
                    self.stop_process(jid);raise APIError('No engine output, nested file changes, or worker CPU/I/O activity for 15 minutes (confirmed twice); process stopped and partial files kept')
                disk = self.storage(reserve=True, drive=target_drive_id)
                if self.get_setting('hold', False) or not disk['writable']:
                    self.stop_process(jid)
                    if not self.get_setting('hold', False) and storage_drives.failover_enabled(self) and job.get('phase','download')=='download':
                        try:
                            alt=storage_drives.select_write_drive(self,preferred_id=job.get('drive'))
                            if alt['drive'].id!=target_drive_id:
                                self.update_job(jid,status='retry',next_try=now()+2,resolved_drive=alt['drive'].id,restart_pending=1,detail=f"{disk['reason']} — switching to {alt['status']['label']}")
                                return
                        except APIError:
                            pass
                    self.update_job(jid, status='blocked', detail='Queue held' if self.get_setting('hold', False) else disk['reason'])
                    return
            reader.join(timeout=3)
            if self.job(jid)['status'] != 'running':
                return
            live = self.live.get(jid, {})
            if process.returncode == 79 and job.get('images_only') and key=='instagram':
                self.update_job(jid,status='done',progress=100,detail='No matching images in the available feed.')
                return
            if process.returncode == 75 and job.get('profile_mode') and key=='instagram':
                if instagram_session:instagram_session.commit()
                if any(p.is_file() and p.suffix.lower() in MEDIA for p in dest.iterdir()):publish(self,job,dest,output)
                self.update_job(jid,status='retry',next_try=now()+random.randint(120,300),position=now(),
                    detail='Checkpoint saved · waiting to continue.',last_error=live.get('log',''))
                return
            if job.get('profile_mode') in ('stories','highlights') and not job['folder']:
                owner=live.get('owner') or job.get('profile_username')
                if owner:
                    relative='Instagram/'+safe_relative(owner)
                    output=self.destination(relative,create=True,drive=target_drive_id)
                    self.update_job(jid,subdir=relative,profile_username=owner);job={**job,'subdir':relative}
                elif process.returncode==0:
                    raise APIError('Instagram did not identify the story owner; media kept in staging. Choose a custom folder to retry.')
            if process.returncode == 0:
                if instagram_session:
                    try:
                        instagram_session.commit()
                    except OSError:
                        live['log'] = (live.get('log','')+'\nSession refresh could not be saved; the previously stored session was kept.')[-8000:]
                if job['layout']==2:
                    self.update_job(jid,phase='publish',name=live.get('name',job['name']))
                    publish(self, job, dest, output)
                self.update_job(jid, status='done', progress=100, detail=('Available profile feed finished; saved to ' if job.get('profile_mode') else 'Saved to ') + relative,
                    name=live.get('name', job['name']), last_error=live.get('log', '')[-8000:])
                if job['layout']==2:
                    self.clean_metadata(dest, drive=target_drive_id)
            else:
                if job.get('profile_mode') and job['layout']==2:
                    # Keep the original authentication/rate-limit error if nothing was downloaded.
                    if any(p.is_file() and p.suffix.lower() in MEDIA for p in dest.iterdir()) or self.rows('SELECT source FROM published WHERE job=?',(jid,)):
                        publish(self,job,dest,output)
                raise APIError(live.get('log', '')[-8000:] or f'Downloader exited with code {process.returncode}')
        except Exception as exc:
            fresh = self.job(jid)
            if fresh['status']=='running':
                attempts = max(fresh['attempts'], attempt_num)
                error = ( '\n'.join(self.live.get(jid,{}).get('diagnostic_errors',[]))[:2500]+'\n'+platforms.redact(str(exc), self.state)[-5500:]).strip()
                try:
                    import job_logs
                    job_logs.append(self.state,jid,'Download failed: '+error)
                except (OSError,ValueError):
                    pass
                category, detail = platforms.failure_kind(error)
                self.queue_notice(job,error)
                cycle_attempts=max(1,attempts-job.get('retry_base',0))
                social=platforms.platform_for(job['url'])
                instagram_stop=instagram_policy.failure(self,category,error,social) if social in ('instagram','threads') else None
                profile_retry=not instagram_stop and job.get('profile_mode') in ('posts','reels','everything','avatar') and job['kind']=='instagram' and category in ('transient',) and cycle_attempts<=96
                again = profile_retry or (category=='transient' and cycle_attempts <= self.get_setting('retry_count', 3))
                delay=min(1800,60*2**min(cycle_attempts-1,5))
                if profile_retry:delay=min(delay,self.get_setting('instagram_cooldown_minutes',15)*60)
                if profile_retry:detail='Incomplete · retry scheduled.'
                if instagram_stop:
                    again=category=='rate_limit' and cycle_attempts<=self.get_setting('retry_count',3)
                    if again:delay=max(0,self.get_setting(social+'_cooldown_until',now())-now())
                    detail=instagram_stop
                self.update_job(jid, status='retry' if again else 'error', attempts=attempts,
                    next_try=now() + delay,
                    last_error=error, error_kind=category, detail=detail if category!='transient' or again else 'Needs attention')
        finally:
            try:
                if platforms.platform_for(job['url']) in ('instagram','threads'):instagram_policy.finish(self,platforms.platform_for(job['url']))
            except Exception as exc:
                print('Queue pacing cleanup:',type(exc).__name__,str(exc),flush=True)
            try:
                if instagram_session:instagram_session.close()
            except Exception as exc:
                print('Session cleanup:',type(exc).__name__,str(exc),flush=True)
            with self.lock:
                removed=self.rows('SELECT remove_requested FROM jobs WHERE id=?',(jid,))
                if removed and removed[0]['remove_requested']:
                    self.db.execute('DELETE FROM published WHERE job=?',(jid,))
                    self.db.execute('DELETE FROM jobs WHERE id=?',(jid,));self.db.commit()
                self.processes.pop(jid,None);self.workers.pop(jid,None)
                if self.current==jid:self.current=next(iter(self.processes),None)
                if self.process is process:self.process=next(iter(self.processes.values()),None)
            self.flush_usage(force=True)
            self.live.pop(jid, None)
            if not self.stop.is_set() and not job.get('remote'):
                saved=self.rows('SELECT status FROM jobs WHERE id=?',(jid,))
                if saved and saved[0]['status']=='done':
                    from storage_tools import queue_thumbnails
                    done_job=self.job(jid)
                    d_root=self.resolve_drive(done_job.get('resolved_drive') or done_job.get('drive') or None).root
                    paths=[d_root/done_job['folder']/done_job['subdir']/r['target'] for r in self.rows('SELECT target FROM published WHERE job=? AND complete=1',(jid,))]
                    queue_thumbnails(self,paths,embed=True)
            (self.state / ('video-' + jid + '.json')).unlink(missing_ok=True)
            (self.state / ('instagram-' + jid + '.json')).unlink(missing_ok=True)
            (self.state / ('gallery-' + jid + '.json')).unlink(missing_ok=True)
            (self.state / ('profile-' + jid + '.json')).unlink(missing_ok=True)

    def enforce_media_limit(self):
        with self.lock:
            limit=max(1,min(engine_settings.RANGES['simultaneous_downloads'][1],int(self.get_setting('simultaneous_downloads',1))))
            active=sorted((self.job(jid) for jid in self.workers),key=lambda j:(j['position'],j['created'],j['id']))
            running=[j for j in active if j['status']=='running' and j.get('queue_lane','base')=='base']
            for job in running[limit:]:
                self.update_job(job['id'],status='queued',next_try=0,detail='Returning to queue: concurrent download limit reduced')
            return limit

    def media_tick(self):
        import storage_drives
        with self.lock:
            instagram_policy.reconcile_instagram_cooldown(self,migration=True)
            instagram_policy.migrate_threads_cooldown(self)
            instagram_policy.migrate_auth_review(self)
            limit=self.enforce_media_limit()
            if self.get_setting('hold',False):return
            active_ids=list(self.workers)
            if active_ids:
                placeholders=','.join('?' for _ in active_ids)
                active_rows=self.rows('SELECT id,url,queue_lane FROM jobs WHERE id IN ('+placeholders+')',tuple(active_ids))
            else:
                active_rows=[]
            available={lane:cap-sum((j.get('queue_lane') or 'base')==lane for j in active_rows) for lane,cap in (('base',limit),('instagram',1),('threads',1))}
            self.queue_resource_notice=''
            cols = getattr(self, '_snapshot_job_cols', '*')
            rows=self.rows(f"SELECT {cols} FROM jobs WHERE status IN ('queued','retry','blocked') AND next_try<=? ORDER BY position",(now(),))
        if not rows:
            return
        general=[r for r in rows if (r.get('queue_lane') or 'base')=='base']
        social=sorted((r for r in rows if (r.get('queue_lane') or 'base')!='base'),key=lambda r:(r.get('profile_mode')!='stories',r['position'],r['id']))
        ordered_rows=general+social

        # Probe storage outside self.lock so slow mounts never block web sessions or /api/folders.
        checked=[]
        storage_cache={}
        has_custom_storage='storage' in self.__dict__
        active_set=set(active_ids)
        for row in ordered_rows:
            lane=row.get('queue_lane') or 'base'
            if available.get(lane,0)<=0 or row['id'] in active_set:
                continue
            storage_err=None
            if not row.get('remote'):
                if has_custom_storage:
                    key=('custom',)
                    if key not in storage_cache:
                        st=self.storage(reserve=True)
                        storage_cache[key]=None if st.get('writable',st.get('ready')) else (st.get('reason') or 'External Storage is unavailable')
                    storage_err=storage_cache[key]
                elif row.get('phase')=='publish' and row.get('resolved_drive'):
                    key=('publish',row['resolved_drive'])
                    if key not in storage_cache:
                        st=self.storage(reserve=False,drive=row['resolved_drive'])
                        storage_cache[key]=None if st['ready'] else st['reason']
                    storage_err=storage_cache[key]
                else:
                    pref=row.get('resolved_drive') or row.get('drive') or ''
                    key=('write',pref,row.get('drive') or '')
                    if key not in storage_cache:
                        err=None
                        try:
                            storage_drives.select_write_drive(self,preferred_id=pref)
                        except APIError as exc:
                            try:
                                if row.get('resolved_drive') and storage_drives.failover_enabled(self):
                                    storage_drives.select_write_drive(self,preferred_id=row.get('drive'))
                                else:
                                    raise exc
                            except APIError as exc2:
                                err=str(exc2)
                        storage_cache[key]=err
                    storage_err=storage_cache[key]
            checked.append((row,storage_err))
        if not checked:
            return

        with self.lock:
            if self.get_setting('hold',False):return
            limit=self.enforce_media_limit()
            active_ids=list(self.workers)
            if active_ids:
                placeholders=','.join('?' for _ in active_ids)
                active_rows=self.rows('SELECT id,url,queue_lane FROM jobs WHERE id IN ('+placeholders+')',tuple(active_ids))
            else:
                active_rows=[]
            available={lane:cap-sum((j.get('queue_lane') or 'base')==lane for j in active_rows) for lane,cap in (('base',limit),('instagram',1),('threads',1))}
            running_platforms={platforms.platform_for(r['url']) for r in active_rows}
            for row,storage_err in checked:
                lane=row.get('queue_lane') or 'base'
                if available[lane]<=0:continue
                if row['id'] in self.workers:continue
                fresh=self.rows('SELECT status,detail,remove_requested FROM jobs WHERE id=?',(row['id'],))
                if not fresh or fresh[0]['remove_requested'] or fresh[0]['status'] not in ('queued','retry','blocked'):
                    continue
                if storage_err:
                    if fresh[0]['status']!='blocked' or fresh[0].get('detail')!=storage_err:
                        self.update_job(row['id'],status='blocked',detail=storage_err)
                    continue
                key=platforms.platform_for(row['url'])
                if key in ('instagram','threads') and not instagram_policy.eligible(self,row,key):
                    notice=key.title()+' · waiting'
                    if fresh[0].get('detail')!=notice:self.update_job(row['id'],detail=notice)
                    continue
                if key in ('instagram','threads','facebook') and key in running_platforms:continue
                thread=threading.Thread(target=self.run_job,args=(row,),daemon=True)
                self.workers[row['id']]=thread
                thread.start();available[lane]-=1
                running_platforms.add(key)

    def media_loop(self):
        while not self.stop.wait(1):
            try:self.media_tick()
            except Exception as exc:print('Queue monitor:',type(exc).__name__,str(exc),flush=True)

    def apply_torrent_settings(self):
        s = self.settings()
        result = self.rpc.call('session-set', {
            'download-queue-enabled': True, 'download-queue-size': s['torrent_concurrency'],
            'seed-queue-enabled': True, 'seed-queue-size': 1, 'queue-stalled-enabled': False,
            'speed-limit-down-enabled': bool(s['torrent_down_kib']), 'speed-limit-down': s['torrent_down_kib'],
            'speed-limit-up-enabled': True, 'speed-limit-up': max(1, s['torrent_up_kib']),
            'seedRatioLimited': True, 'seedRatioLimit': s['seed_ratio'],
            'peer-limit-global': s['torrent_peers_global'], 'peer-limit-per-torrent': s['torrent_peers_per_torrent'],
            'cache-size-mb': min(16,max(2,s['torrent_memory_mib']//64)), 'port-forwarding-enabled': False, 'preallocation': 0,
        })
        # Session defaults alone do not replace limits stored on existing torrents.
        torrents=self.rpc.call('torrent-get',{'fields':['id','downloadDir']}).get('torrents',[])
        ids=[t['id'] for t in torrents if self.owned_torrent(t)]
        if ids:self.rpc.call('torrent-set',{'ids':ids,'peer-limit':s['torrent_peers_per_torrent']})
        return result

    def owned_torrent(self, torrent):
        try:
            return self.find_drive_for_path(Path(torrent['downloadDir'])) is not None
        except (KeyError, OSError):
            return False

    def remove_completed_torrents(self, data):
        if data.get('confirm') is not True:
            raise APIError('Confirm removing completed torrent entries')
        # Share serialization with torrent submissions, actions and queue control.
        with self.file_lock:
            blocked=set(self.get_setting('blocked_torrents', []))
            fields=['hashString','downloadDir','status','percentDone','metadataPercentComplete',
                    'totalSize','haveValid','leftUntilDone','error']
            items=self.rpc.call('torrent-get', {'fields':fields}).get('torrents', [])
            ids=[t['hashString'] for t in items
                 if self.owned_torrent(t) and t.get('hashString') and t['hashString'] not in blocked
                 and t.get('status') == 0 and t.get('percentDone') == 1
                 and t.get('metadataPercentComplete') == 1 and t.get('leftUntilDone') == 0
                 and t.get('error') == 0 and t.get('totalSize',0) > 0
                 and t.get('haveValid',-1) >= t['totalSize']]
            if ids:
                self.rpc.call('torrent-remove', {'ids':ids, 'delete-local-data':False})
                with self.lock:
                    self.torrents=[t for t in self.torrents if t.get('hashString') not in ids]
                from activities import record
                record(self,'torrent',f'Removed {len(ids)} completed torrent entries; downloaded files kept')
            return {'ok':True,'removed':len(ids)}

    def torrent_loop(self):
        configured = False
        while not self.stop.is_set():
            try:
                if not configured or getattr(self,'torrent_settings_dirty',False):
                    self.torrent_settings_dirty=False
                    self.apply_torrent_settings()
                    configured = True
                result = self.rpc.call('torrent-get', {'fields': ['id','hashString','name','status','percentDone',
                    'rateDownload','rateUpload','eta','totalSize','errorString','uploadRatio','downloadDir','metadataPercentComplete','queuePosition','peersConnected','peersSendingToUs','peersGettingFromUs','trackerStats','downloadedEver','uploadedEver','addedDate']})
                all_torrents = result.get('torrents', [])
                items = [t for t in all_torrents if self.owned_torrent(t)]
                self.record_owned_torrent_usage(items)
                from torrent_ownership import remember
                remember(self,all_torrents)
                with self.lock:
                    self.torrents = items
                    self.torrent_error = ''
                blocked = self.get_setting('blocked_torrents', [])
                held = bool(self.get_setting('hold', False))
                def torrent_writable(t):
                    if held:return False
                    spec=self.find_drive_for_path(Path(t.get('downloadDir','')))
                    return bool(spec and self.storage(reserve=True,drive=spec.id)['writable'])
                need_block = [t['hashString'] for t in items if t['status'] != 0 and not torrent_writable(t)]
                if need_block:
                    self.set_setting('blocked_torrents', list(set(blocked + need_block)))
                    self.rpc.call('torrent-stop', {'ids': need_block})
                if blocked and not held:
                    can_start = [t['hashString'] for t in items if t['hashString'] in blocked and torrent_writable(t)]
                    if can_start:
                        self.rpc.call('torrent-start', {'ids': can_start})
                    remaining = [h for h in blocked if h not in can_start]
                    if remaining != blocked:
                        self.set_setting('blocked_torrents', remaining)
            except Exception as exc:
                with self.lock:
                    self.torrent_error = str(exc)
                configured = False
            self.stop.wait(4)

    def start(self):
        import schedules
        if (self.state/'folder-rename.json').exists() and self.storage(reserve=False)['ready']:
            from fileops import finish_folder_rename
            with self.file_lock:finish_folder_rename(self)
        for function in (self.media_loop, self.torrent_loop,self.notification_loop,self.health_loop,self.tasks.loop,lambda:schedules.loop(self)):
            thread = threading.Thread(target=function, daemon=True)
            thread.start()
            self.threads.append(thread)

    def close(self):
        self.tasks.closing = True
        self.remote_servers.close()
        self.speedtest.close()
        self.stop.set()
        for thread in self.threads:
            thread.join(timeout=12)
        self.stop_process()
        for thread in list(self.workers.values()):thread.join(timeout=15)
        self.flush_usage(force=True)
        with self.lock:
            self.db.close()

    def live_progress(self,jid):
        live=dict(self.live.get(jid,{}))
        stamp=live.get('progress_at')
        if stamp is not None and live.get('transfer_state')=='downloading' and time.monotonic()-stamp>10:
            live.update(speed=0,eta=None,transfer_state='waiting')
        return live

    def snapshot(self):
        import storage_drives
        import vpn as vpn_mod
        import folder_rules
        import ytdlp_plugins
        plugin_rows = ytdlp_plugins.records(self.state)
        sql = getattr(self, '_snapshot_job_sql', "SELECT * FROM jobs WHERE remove_requested=0 ORDER BY CASE WHEN status='running' THEN 0 WHEN status IN ('queued','retry','blocked','paused') THEN 1 ELSE 2 END, CASE WHEN status IN ('queued','retry','blocked','paused') THEN position ELSE -created END LIMIT 10000")
        with self.lock:
            jobs = self.rows(sql)
            saved = self.all_settings()
            torrents = list(self.torrents)
            torrent_error = self.torrent_error
            notice = self.queue_resource_notice
        live_ids = set(self.live)
        for job in jobs:
            if job['id'] in live_ids:
                job.update(self.live_progress(job['id']))
            job.pop('last_error', None)
        if 'storage' in self.__dict__:
            storage_info = self.storage()
            drives_info = storage_drives.all_status(self)
        else:
            drives_info = storage_drives.all_status(self)
            storage_info = storage_drives.aggregate_storage_summary(self, reserve=True, _all_status=drives_info)
        settings_vals = {k: saved.get(k, v) for k, v in DEFAULTS.items()}
        settings_vals['simultaneous_downloads'] = max(1, min(engine_settings.RANGES['simultaneous_downloads'][1], int(settings_vals['simultaneous_downloads'])))
        rapid_raw = str(saved.get('instagram_rapidapi_keys', '') or '')
        rapid_keys = rapid_raw.split()
        tg_token = str(saved.get('telegram_bot_token', '') or '')
        return {'threads_policy':{'next_start':saved.get('threads_next_start',0),'review':saved.get('threads_review_required',False),'cooldown_until':saved.get('threads_cooldown_until',0)},'instagram_policy':{'review':saved.get('instagram_review_required',False),'cooldown_until':saved.get('instagram_cooldown_until',0),'next_start':saved.get('instagram_next_start',0)},'queue_resource_notice':notice,'storage': storage_info, 'drives': drives_info, 'vpn': vpn_mod.summary(self), 'folder_rules': folder_rules.list_rules(self), 'plugin_stats': {'total': len(plugin_rows), 'enabled': sum(1 for r in plugin_rows if r.get('enabled'))}, 'jobs': jobs, 'torrents': torrents,
                'torrent_error': torrent_error, 'telegram_result':saved.get('telegram_last_result',{}), 'settings_schema':engine_settings.schema(), 'settings': {**settings_vals,'instagram_rapidapi_saved_keys':['••••'+k[-4:] if len(k)>4 else '••••' for k in rapid_keys],'instagram_rapidapi_keys':'','instagram_rapidapi_key_count':len(rapid_keys),'telegram_bot_token':'','telegram_token_set':bool(tg_token)}, 'speedtest': self.speedtest.snapshot(),
                'cookies': {s: (self.state / ('cookies-' + s + '.txt')).exists() for s in COOKIE_SLOTS},
                'platforms': platforms.preferences(saved.get('platforms', {})), 'cookie_status': {s: platforms.cookie_status(self.state,s) for s in COOKIE_SLOTS},
                'engine_versions':self.engine_versions,'uptime': int(now()-self.started), 'version': '3.4.1', 'about': {'name': 'ZDL', 'version': '3.4.1', 'semver': {'major': 3, 'minor': 4, 'patch': 1}, 'python': f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}', 'app_dir': str(HERE), 'state_dir': str(self.state), 'storage_root': str(self.root)}, 'tools': {'facebook_browser': profiles.browser_ready(), 'local_url': 'http://zed.local', 'local_enabled': Path('/etc/zedair/local-address-enabled').exists()}, 'session_days': DAYS}

    def add_stories(self,data):
        from instagram_story import target
        if not self.platform_settings()['instagram']['enabled']:raise APIError('Enable Instagram in Settings first')
        mode=data.get('mode','stories');owner,url=target(data.get('profile',''),mode)
        if not platforms.cookie_status(self.state,'instagram')['usable']:raise APIError('Add a usable Instagram session in Settings first')
        folder=safe_relative(data.get('folder',''))
        with self.lock:
            if self.rows("SELECT id FROM jobs WHERE url=? AND remove_requested=0 AND status IN ('queued','running','paused','retry','blocked')",(url,)):raise APIError('This story/highlight collection is already queued')
            if self.db.execute('SELECT count(*) FROM jobs').fetchone()[0]>=10000:raise APIError('History is full; clear finished history')
            jid=secrets.token_hex(6);subdir='' if folder else ('Instagram/'+owner if owner else 'Instagram')
            stamp=now()
            self.db.execute("""INSERT INTO jobs(id,url,kind,folder,name,subdir,quality,playlist,subtitles,cookie_profile,status,created,updated,position,layout,profile_mode,profile_username,queue_lane)
                VALUES(?,?,?,?,?,?,'best',0,0,'instagram','queued',?,?,?,2,?,?,'instagram')""",(jid,url,'instagram',folder,'Instagram '+mode,subdir,stamp,stamp,self.next_position(),mode,owner))
            self.db.commit()
        return {'id':jid,'destination':'External Storage/'+(folder or ('Instagram/'+(owner or '<resolved owner>')))}

    def record_usage(self,jid,count):
        if count<=0:return
        rows=self.rows('SELECT url FROM jobs WHERE id=?',(jid,))
        if not rows:return
        domain=urllib.parse.urlsplit(rows[0]['url']).hostname or 'unknown'
        hour=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M')
        with self.lock:
            key=(hour,domain);self.usage_pending[key]=self.usage_pending.get(key,0)+count
        self.flush_usage()

    def flush_usage(self,force=False):
        with self.lock:
            if not force and now()-self.usage_flushed<10:return
            for (hour,domain),count in self.usage_pending.items():
                day=hour[:10]
                self.db.execute('INSERT INTO usage_hourly(hour,domain,bytes) VALUES(?,?,?) ON CONFLICT(hour,domain) DO UPDATE SET bytes=bytes+excluded.bytes',(hour,domain,count))
                self.db.execute('INSERT INTO usage(day,domain,bytes) VALUES(?,?,?) ON CONFLICT(day,domain) DO UPDATE SET bytes=bytes+excluded.bytes',(day,domain,count))
            for (hour,domain),count in self.upload_pending.items():
                self.db.execute('INSERT INTO usage_hourly(hour,domain,uploaded) VALUES(?,?,?) ON CONFLICT(hour,domain) DO UPDATE SET uploaded=uploaded+excluded.uploaded',(hour,domain,count))
                self.db.execute('INSERT INTO usage(day,domain,uploaded) VALUES(?,?,?) ON CONFLICT(day,domain) DO UPDATE SET uploaded=uploaded+excluded.uploaded',(hour[:10],domain,count))
            self.db.commit();self.usage_pending.clear();self.upload_pending.clear();self.usage_flushed=now()

    def usage_summary(self,period,start=None,end=None):
        from app_time import summary
        return summary(self,period,start,end)

    def record_direction(self,domain,downloaded=0,uploaded=0):
        hour=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M')
        with self.lock:
            key=(hour,domain)
            if downloaded>0:self.usage_pending[key]=self.usage_pending.get(key,0)+downloaded
            if uploaded>0:self.upload_pending[key]=self.upload_pending.get(key,0)+uploaded
        self.flush_usage()

    def record_torrent_usage(self,stats):
        if not all(type(stats.get(k)) is int and stats[k]>=0 for k in ('downloadedBytes','uploadedBytes')):return
        previous=self.get_setting('torrent_usage_cursor')
        if previous and all(previous.get(k)==stats[k] for k in ('downloadedBytes','uploadedBytes')):return
        if previous:
            delta=lambda k:stats[k]-previous[k] if stats[k]>=previous[k] else stats[k]
            self.record_direction('BitTorrent',delta('downloadedBytes'),delta('uploadedBytes'))
        # Commit counters with their cursor to avoid counting the same poll after restart.
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('torrent_usage_cursor',json.dumps(stats)))
            self.flush_usage(force=True)

    def record_owned_torrent_usage(self,items):
        # downloadedEver is wire payload, not haveValid/totalSize/percentDone.
        # Baseline an unseen torrent; never import historical daemon counters.
        with self.lock:
            old=self.get_setting('owned_torrent_usage',{});current={};fresh=self.get_setting('new_torrent_usage',[])
            remaining=set(fresh)
            for item in items:
                key=str(item.get('hashString',''))+':'+str(item.get('addedDate',''))
                pair=[item.get('downloadedEver'),item.get('uploadedEver')]
                if not all(type(n) is int and n>=0 for n in pair):continue
                current[key]=pair
                if item.get('hashString') in remaining:
                    old[key]=[0,0];remaining.discard(item['hashString'])
                if key in old:
                    delta=[n-p if n>=p else n for n,p in zip(pair,old[key])]
                    self.record_direction('BitTorrent',*delta)
            if current!=old or set(fresh)!=remaining:
                self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('new_torrent_usage',json.dumps(sorted(remaining))))
                self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('owned_torrent_usage',json.dumps(current)))
                self.flush_usage(force=True)

    def queue_notice(self,job,error):
        settings=self.settings()
        if not settings.get('telegram_errors') and not settings.get('telegram_snapshots'):return
        d_root=self.resolve_drive(job.get('resolved_drive') or job.get('drive') or None).root
        photo=None;path=d_root/'.incomplete'/job['id']/'.browser-error.jpg'
        if settings.get('telegram_snapshots') and path.is_file() and not path.is_symlink():
            if path.stat().st_size<=1024*1024:photo=path.read_bytes()
            path.unlink(missing_ok=True)
        if not settings.get('telegram_errors') and not photo:return
        from notifications import format_download_failure
        message=format_download_failure(job,error)
        try:self.notices.put_nowait((message,photo))
        except queue.Full:pass

    def health_loop(self):
        from health_alerts import Monitor
        monitor=Monitor()
        while not self.stop.is_set():
            try:
                import storage_drives
                settings=self.settings()
                summary=storage_drives.all_status(self,reserve=False)
                storage=self.storage(reserve=False) if 'storage' in self.__dict__ else storage_drives.aggregate_storage_summary(self,reserve=False,_all_status=summary)
                snapshot=self.systemstats.snapshot(self.root if storage['ready'] else None, drives=summary['drives'])
                for message in monitor.sample(snapshot,settings,time.monotonic()):
                    try:self.critical_notices.put_nowait((message,None))
                    except queue.Full:pass
            except Exception:
                logging.exception('System alert sampling failed')
            self.stop.wait(5)

    def notification_loop(self):
        from notifications import send,test_delivery,format_test_message,HTML_PREFIXES
        while not self.stop.is_set():
            critical=True
            try:message,photo=self.critical_notices.get_nowait()
            except queue.Empty:
                critical=False
                try:message,photo=self.notices.get(timeout=1)
                except queue.Empty:continue
            settings=self.settings()
            is_test=(not critical and message in (format_test_message(),'ZDL test notification','Zedair test notification'))
            use_html=critical or str(message).startswith(HTML_PREFIXES)
            result=test_delivery(settings) if is_test else send(settings,message,photo,critical=critical,html=use_html)
            # Persist only Telegram-confirmed group migrations; never overwrite a newer edit.
            with self.lock:
                for old,new in result.get('migrations',{}).items():
                    if str(self.get_setting('telegram_chat_id','')).strip()==old and self.get_setting('telegram_bot_token','')==settings.get('telegram_bot_token',''):
                        self.set_setting('telegram_chat_id',new)
            result['sent_at']=now()
            if not self.stop.is_set():self.set_setting('telegram_last_result',result)

    def get_session(self, raw):
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(raw or '')
            token = jar['zedair_session'].value
        except (KeyError, http.cookies.CookieError):
            return None
        found = self.rows('SELECT * FROM sessions WHERE token=? AND expires>?', (digest(token), now()))
        return found[0] if found else None

    def new_session(self):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.write('DELETE FROM sessions WHERE expires<?', (now(),))
        self.write('INSERT INTO sessions VALUES (?,?,?)', (digest(token), csrf, now()+DAYS*86400))
        # Bound active sessions without logging out ordinary household use.
        self.write('DELETE FROM sessions WHERE token NOT IN (SELECT token FROM sessions ORDER BY expires DESC LIMIT 30)')
        return token, csrf

    def throttle(self, ip):
        with self.lock:
            q = self.failures[ip]
            while q and q[0] < now()-900:
                q.popleft()
            if len(q) >= 10:
                raise APIError('Too many login attempts. Try again in 15 minutes.', 429)
            q.append(now())
            if len(self.failures) > 1000:
                self.failures.clear()


def _accepts_gzip(header):
    """Return True when the HTTP Accept-Encoding header permits gzip responses."""
    for item in (header or '').lower().split(','):
        name, _, params = item.partition(';')
        if name.strip() == 'gzip' and not re.search(r'\bq\s*=\s*0(?:\.0+)?\b', params):
            return True
    return False


class Handler(BaseHTTPRequestHandler):
    server_version = 'ZDL'
    protocol_version = 'HTTP/1.1'

    @property
    def desk(self):
        return self.server.desk

    def setup(self):
        super().setup()
        # Browsers may preconnect without sending a request. Do not let these
        # idle sockets reserve all sixteen workers for thirty seconds.
        self.connection.settimeout(5)

    def parse_request(self):
        valid=super().parse_request()
        if valid:self.connection.settimeout(30)  # Preserve the upload/body timeout.
        return valid

    def end_headers(self):
        # A thread belongs to a TCP connection, not one HTTP request. Idle
        # keep-alive sockets otherwise retain the bounded request slots.
        self.send_header('Connection','close')
        self.close_connection=True
        super().end_headers()

    def handle(self):
        try:super().handle()
        except (ConnectionResetError,BrokenPipeError):pass  # Client disconnected.

    def log_message(self, fmt, *args):
        pass  # Do not put URLs or browser cookies into the system journal.

    def headers_common(self,cache='no-store'):
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

    def reply(self, data, status=200, cookie=None):
        req_path=urllib.parse.urlsplit(self.path).path
        is_upload_chunk=(req_path=='/api/files/upload' and isinstance(data,dict) and 'offset' in data)
        if self.command=='POST' and not is_upload_chunk and not (status<400 and getattr(self,'_audit_skip',False)):
            import activities
            err=data.get('error','') if isinstance(data,dict) else ''
            summary=getattr(self,'_audit_detail',None) or 'Completed'
            detail=(f'Failed ({status}): {err}' if status>=400 and err else f'Failed ({status})' if status>=400 else summary)
            activities.record(self.desk,'web '+req_path,detail,category='errors' if status>=400 else getattr(self,'_audit_category',None))
        raw = json.dumps(data, ensure_ascii=False).encode()
        use_gzip = len(raw) >= 1024 and _accepts_gzip(self.headers.get('Accept-Encoding'))
        if use_gzip:
            raw = gzip.compress(raw, compresslevel=4)
        self.send_response(status)
        self.headers_common()
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        if use_gzip:
            self.send_header('Content-Encoding', 'gzip')
            self.send_header('Vary', 'Accept-Encoding')
        self.send_header('Content-Length', str(len(raw)))
        if cookie is not None:
            flag = '; Secure' if self.desk.config.get('tls_cert') else ''
            self.send_header('Set-Cookie', f'zedair_session={cookie}; Path=/; HttpOnly; SameSite=Strict; Max-Age={DAYS*86400 if cookie else 0}{flag}')
        self.end_headers()
        if self.command!='HEAD':
            self.wfile.write(raw)

    def read_json(self):
        if self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json':
            raise APIError('JSON requests are required', 415)
        length = int(self.headers.get('Content-Length', '0'))
        if length <= 0 or length > 12*1024*1024:
            self.close_connection = True
            raise APIError('Request is empty or too large', 413)
        try:
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (ValueError, UnicodeError):
            raise APIError('Invalid JSON')

    def require_session(self, mutation=False):
        session = self.desk.get_session(self.headers.get('Cookie'))
        if not session:
            raise APIError('Please sign in', 401)
        if mutation and not hmac.compare_digest(self.headers.get('X-Zedair-CSRF', ''), session['csrf']):
            raise APIError('Refresh this page before making changes', 403)
        return session

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self.get()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (APIError, ValueError, OSError) as exc:
            self.reply({'error': str(exc)}, getattr(exc, 'status', 400))
        except Exception:
            self.reply({'error': 'Unexpected server error; inspect the service journal'}, 500)

    def get(self):
        p = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(p.query)
        d = self.desk
        static_routes = {
            '/': 'index.html',
            '/reels': 'reels.html',
            '/reels/': 'reels.html',
            '/reels/settings': 'reels.html',
            '/app.js': 'app.js',
            '/extras.js': 'extras.js',
            '/queue_ux.js': 'queue_ux.js',
            '/cleaner.js': 'cleaner.js',
            '/vpn.js': 'vpn.js',
            '/reels.js': 'reels.js',
            '/style.css': 'style.css',
            '/reels.css': 'reels.css',
            '/favicon.svg': 'favicon.svg',
        }
        if p.path in static_routes:
            file = HERE / 'static' / static_routes[p.path]
            raw = file.read_bytes()
            self.send_response(200)
            self.headers_common()
            self.send_header('Content-Type', (mimetypes.guess_type(str(file))[0] or 'text/plain') + '; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            if self.command!='HEAD':
                self.wfile.write(raw)
            return
        if p.path == '/api/auth':
            session = d.get_session(self.headers.get('Cookie'))
            admin = d.rows('SELECT username FROM admin')
            self.reply({'setup': not bool(admin), 'authenticated': bool(session),
                        'username': admin[0]['username'] if session and admin else '',
                        'csrf': session['csrf'] if session else ''})
            return
        self.require_session()
        if p.path == '/api/state':
            self.reply(d.snapshot())
        elif p.path == '/api/tasks':
            self.reply({'tasks':d.tasks.public(query.get('id',[None])[0])})
        elif p.path == '/api/activity':
            before=int(query.get('before',['9223372036854775807'])[0])
            term=query.get('q',[''])[0][:120]
            cat=query.get('category',['all'])[0]
            clauses=['id<?','(event LIKE ? OR detail LIKE ?)']
            params=[before,'%'+term+'%','%'+term+'%']
            if cat=='errors':
                clauses.append("(category='errors' OR event LIKE '%error%' OR event LIKE '%failed%' OR event LIKE '%did not occur%' OR event LIKE '%skipped%')")
            elif cat in ('downloads','storage','backups','system'):
                clauses.append('category=?')
                params.append(cat)
            elif cat!='all':
                raise APIError('Invalid activity category')
            sql='SELECT * FROM activity WHERE '+' AND '.join(clauses)+' ORDER BY id DESC LIMIT 30'
            self.reply({'entries':d.rows(sql,tuple(params))})
        elif p.path == '/api/processes':
            from activities import processes
            self.reply({'processes':processes(d)})
        elif p.path == '/api/remotes':
            self.reply({'remotes':d.remotes.names(),'config_path':str(d.remotes.config),'pending':[name for name,value in dict(d.remotes.questions).items() if value]})
        elif p.path == '/api/remotes/serve':
            self.reply(d.remote_servers.public())
        elif p.path == '/api/remotes/files':
            self.reply(d.remotes.files(query.get('remote',[''])[0],query.get('path',[''])[0]))
        elif p.path == '/api/remotes/providers':
            self.reply({'providers':d.remotes.providers()})
        elif p.path == '/api/remotes/browse':
            self.reply(d.remotes.browse(query.get('remote',[''])[0],query.get('path',[''])[0]))
        elif p.path == '/api/timezones':
            from zoneinfo import available_timezones
            self.reply({'timezones':sorted(available_timezones())})
        elif p.path == '/api/backups':
            self.reply({'backups':d.rows('SELECT remote,path,created FROM backups ORDER BY created DESC LIMIT 20')})
        elif p.path == '/api/schedules':
            self.reply({k:d.get_setting(k+'_schedule',{}) for k in ('backup','reboot')})
        elif p.path == '/api/folder-suggestions':
            prefix=query.get('prefix',[''])[0]
            drive_req=query.get('drive',[''])[0]
            if len(prefix)>220:raise APIError('Folder path too long')
            parent,_,leaf=prefix.rpartition('/')
            root=d.destination(parent,reserve=False,drive=drive_req)
            paths=[]
            with os.scandir(root) as entries:
                for entry in entries:
                    if not entry.name.startswith('.') and not entry.is_symlink() and entry.is_dir(follow_symlinks=False) and entry.name.casefold().startswith(leaf.casefold()):
                        paths.append('/'.join(p for p in (parent,entry.name) if p))
                        if len(paths)>=50:break
            self.reply({'paths':sorted(paths,key=str.casefold)});return
        elif p.path == '/api/drives':
            import storage_drives
            self.reply({**storage_drives.all_status(d), 'detected': storage_drives.discover_block_devices(d)})
        elif p.path == '/api/vpn':
            import vpn as vpn_mod
            self.reply(vpn_mod.full_status(d, refresh_geo=query.get('refresh', [''])[0] == '1'))
        elif p.path == '/api/folder-rules':
            import folder_rules
            self.reply({'rules': folder_rules.list_rules(d)})
        elif p.path == '/api/system/control':
            try:self.reply(json.loads(Path('/var/lib/zedair-updates/system.json').read_text()))
            except (OSError,ValueError):self.reply({})
        elif p.path == '/api/thumbnails':
            from storage_tools import VIDEO,thumbnail_status,queue_thumbnails,stamp
            names=query.get('name',[])
            drive_req=query.get('drive',[''])[0]
            spec=d.resolve_drive(drive_req)
            if len(names)>100:raise APIError('Request at most 100 previews')
            folder=d.destination(query.get('path',[''])[0],reserve=False,drive=spec.id)
            pending=[];entries=[]
            for name in names:
                if '/' in name or '\\' in name or not name or name in ('.','..') or name.startswith('.'):raise APIError('Use filenames inside the current folder')
                target=folder/name
                if target.is_symlink() or target.suffix.lower() not in VIDEO or not target.is_file():continue
                state=thumbnail_status(d,target)
                entries.append({'name':name,'thumbnail':state=='ready','thumbnail_state':state,'thumbnail_version':stamp(target)})
                if state=='pending':pending.append(target)
            if pending:queue_thumbnails(d,pending)
            self.reply({'entries':entries})
        elif p.path == '/api/thumbnail':
            from storage_tools import thumbnail_path,IMAGE
            drive_req=query.get('drive',[''])[0]
            spec=d.resolve_drive(drive_req)
            target=d.destination(query.get('path',[''])[0],reserve=False,drive=spec.id)
            if target.is_dir():
                key=target.relative_to(spec.root).as_posix();cover=d.rows('SELECT name FROM covers WHERE drive=? AND folder=?',(spec.id,key))
                if not cover:raise APIError('No folder cover',404)
                name=cover[0]['name']
                if '/' in name or '\\' in name:raise APIError('Invalid cover',404)
                target=d.destination(str((target/name).relative_to(spec.root)),reserve=False,drive=spec.id)
                file=target if target.suffix.lower() in IMAGE else None
            else:file=thumbnail_path(d,target)
            if not file or file.is_symlink() or not file.is_file():raise APIError('Thumbnail pending',404)
            if file.stat().st_size>16*1024*1024:raise APIError('Cover image is too large',413)
            raw=file.read_bytes()
            self.send_response(200);self.headers_common(cache='private, max-age=300');self.send_header('Content-Type',mimetypes.guess_type(str(file))[0] or 'image/jpeg');self.send_header('Content-Length',str(len(raw)));self.end_headers()
            if self.command!='HEAD':self.wfile.write(raw)
        elif p.path == '/api/usage':
            self.reply(d.usage_summary(query.get('period',['day'])[0],query.get('start',[None])[0],query.get('end',[None])[0]))
        elif p.path == '/api/engines':
            from maintenance import inventory
            self.reply(inventory(d,check=query.get('check',[''])[0]=='1'))
        elif p.path == '/api/favicon':
            from maintenance import favicon
            raw,mime=favicon(d,query.get('id',[''])[0])
            self.send_response(200);self.headers_common(cache='private, max-age=3600');self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(raw)));self.end_headers()
            if self.command!='HEAD':self.wfile.write(raw)
        elif p.path == '/api/system':
            import storage_drives
            summary=storage_drives.all_status(d,reserve=False)
            storage=storage_drives.aggregate_storage_summary(d,reserve=False,_all_status=summary)
            self.reply(d.systemstats.snapshot(d.root if storage['ready'] else None, drives=summary['drives']))
        elif p.path == '/api/progress':
            jobs=d.rows("SELECT id,status,name,progress,items,engine FROM jobs WHERE status='running' AND remove_requested=0")
            for job in jobs:
                job.update({k:v for k,v in d.live_progress(job['id']).items() if k in ('progress','progress_unknown','bytes','total_bytes','name','speed','eta','eta_estimated','transfer_state','detail','engine')})
            self.reply({'jobs':jobs})
        elif p.path == '/api/folders':
            relative = query.get('path', [''])[0]
            drive_req = query.get('drive', [''])[0]
            spec = d.resolve_drive(drive_req)
            from fileops import finish_folder_rename
            if (d.state/'folder-rename.json').exists():
                with d.file_lock:finish_folder_rename(d)
            path = d.destination(relative, reserve=False, drive=spec.id)
            if not path.is_dir():
                raise APIError('Folder not found', 404)
            try:
                offset=int(query.get('offset',['0'])[0]);limit=int(query.get('limit',['1000'])[0])
                if offset<0 or not 1<=limit<=1000:raise ValueError()
            except ValueError:raise APIError('Invalid file page')
            sort=query.get('sort',['date'])[0];order=query.get('order',['desc'])[0]
            if sort not in ('name','size','date') or order not in ('asc','desc'):
                raise APIError('Invalid file sort')
            entries=[];sizes_pending=False;sizes_error=''
            folder_sizes={}
            if sort=='size':
                from cleaner import directory_sizes
                folder_sizes,sizes_pending,sizes_error=directory_sizes(d,path)
            dates={r['name']:r for r in d.rows('SELECT name,size,mtime_ns,downloaded FROM file_dates WHERE drive=? AND folder=?',(spec.id,relative))}
            reserved = set()
            for r in d.rows('SELECT p.target,j.folder,j.subdir,j.drive,j.resolved_drive FROM published p JOIN jobs j ON p.job=j.id WHERE p.complete=0'):
                jdrive = r.get('resolved_drive') or r.get('drive') or 'primary'
                if jdrive == spec.id:
                    reserved.add(spec.root/r['folder']/r['subdir']/r['target'])
            # Sort the complete directory before slicing a page; never sort just 24 items.
            with os.scandir(path) as listing:
                for child in listing:
                    item=path/child.name
                    if child.is_symlink() or child.name.startswith('.') or item in reserved:continue
                    if query.get('search',[''])[0].casefold() not in child.name.casefold():continue
                    try:
                        stat=child.stat(follow_symlinks=False);directory=stat_mode.S_ISDIR(stat.st_mode)
                        if not directory and not stat_mode.S_ISREG(stat.st_mode):continue
                        saved=dates.get(item.name)
                        recorded=not directory and saved and saved['size']==stat.st_size and saved['mtime_ns']==stat.st_mtime_ns
                        date=saved['downloaded'] if recorded else stat.st_mtime
                        entries.append({'name':item.name,'directory':directory,'size':stat.st_size if not directory else folder_sizes.get(item.name,0),
                            'size_scanned':directory and sort=='size' and not sizes_pending and not sizes_error,'date':date,'date_source':'downloaded' if recorded else 'modified','thumbnail':False,
                            'preview':'' if directory else preview_type(item.suffix),'stamp':str(stat.st_size)+':'+str(stat.st_mtime_ns)})
                    except FileNotFoundError:continue
            # Deterministic tie ordering prevents repeated/missing files on adjacent pages.
            entries.sort(key=lambda e:(e['name'].casefold(),e['name']))
            entries.sort(key=lambda e:e['name'].casefold() if sort=='name' else e[sort],reverse=order=='desc')
            entries.sort(key=lambda e:not e['directory'])
            if 'adjacent' in query:
                media=[e for e in entries if e['preview']]
                selected=query['adjacent'][0]
                direction=query.get('direction',['0'])[0]
                if direction not in ('-1','0','1'):raise APIError('Invalid preview direction')
                indices=[i for i,e in enumerate(media) if e['name']==selected]
                if not indices:raise APIError('Preview file no longer exists',404)
                i=indices[0];n=i+int(direction)
                self.reply({'entry':media[n] if 0<=n<len(media) else None,'previous':i>0,'next':i+1<len(media)});return
            total=len(entries);entries=entries[offset:offset+limit]
            from storage_tools import VIDEO,IMAGE,thumbnail_status,queue_thumbnails,stamp
            covers_map={r['folder']:r['name'] for r in d.rows('SELECT folder,name FROM covers WHERE drive=?',(spec.id,))}
            pending=[]
            # Inspect covers only for the displayed page, never for every file in the directory.
            for entry in entries:
                target=path/entry['name']
                try:
                    if entry['directory']:
                        rel_dir=(relative+'/'+entry['name']) if relative else entry['name']
                        cname=covers_map.get(rel_dir)
                        cover=None
                        if isinstance(cname,str) and '/' not in cname and '\\' not in cname:
                            cand=target/cname
                            if cand.is_file() and not cand.is_symlink() and cand.suffix.lower() in IMAGE:cover=cand
                        entry['thumbnail']=bool(cover)
                        if cover:entry['thumbnail_version']=stamp(cover)+':'+cover.name
                    elif target.suffix.lower() in VIDEO:
                        state=thumbnail_status(d,target);entry['thumbnail_state']=state;entry['thumbnail']=state=='ready';entry['thumbnail_version']=entry['stamp']
                        if state=='pending':pending.append(target)
                except FileNotFoundError:pass
            if pending:queue_thumbnails(d,pending)
            self.reply({'drive':spec.id,'path':relative,'entries':entries,'limit':limit,'offset':offset,'total':total,'more':offset+len(entries)<total,'sort':sort,'order':order,'sizes_pending':sizes_pending,'sizes_error':sizes_error})
        elif p.path == '/api/speedtest/history.csv':
            raw=history_csv(d.speedtest.history(),d.get_setting('timezone','Asia/Kolkata'))
            self.send_response(200);self.headers_common()
            self.send_header('Content-Type','text/csv; charset=utf-8')
            self.send_header('Content-Disposition','attachment; filename="zdl-speed-tests.csv"')
            self.send_header('Content-Length',str(len(raw)));self.end_headers()
            if self.command!='HEAD':self.wfile.write(raw)
        elif p.path in ('/api/file','/api/preview'):
            drive_req = query.get('drive', [''])[0]
            file = d.destination(query.get('path', [''])[0], reserve=False, drive=drive_req)
            if not file.is_file():
                raise APIError('File not found', 404)
            inline=p.path=='/api/preview'
            media=PREVIEW_MIME.get(file.suffix.lower())
            if inline and not media:
                raise APIError('This file type cannot be previewed safely. Use Download instead.',415)
            with file.open('rb') as stream:
                stat_fd=os.fstat(stream.fileno())
                size=stat_fd.st_size
                try:
                    start,end=parse_range(self.headers.get('Range'),size)
                except ValueError:
                    self.send_response(416);self.headers_common()
                    self.send_header('Content-Range',f'bytes */{size}')
                    self.send_header('Content-Length','0');self.end_headers();return
                ranged=self.headers.get('Range') is not None
                cache_policy='private, max-age=600' if inline and query.get('v',[''])[0]==f'{size}:{stat_fd.st_mtime_ns}' else 'no-store'
                self.send_response(206 if ranged else 200)
                self.headers_common(cache=cache_policy)
                self.send_header('Content-Type',media if inline else 'application/octet-stream')
                disposition='inline' if inline else 'attachment'
                self.send_header('Content-Disposition',disposition+"; filename*=UTF-8''"+urllib.parse.quote(file.name))
                self.send_header('Accept-Ranges','bytes')
                if ranged:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
                self.send_header('Content-Length',str(max(0,end-start+1)))
                self.end_headers()
                if self.command=='HEAD':return
                stream.seek(start)
                remaining=end-start+1
                while remaining>0:
                    block=stream.read(min(256*1024,remaining))
                    if not block:break
                    self.wfile.write(block);remaining-=len(block)
        elif p.path == '/api/cleaner':
            import cleaner
            self.reply(cleaner.result(
                d,
                query.get('id',[''])[0],
                int(query.get('threshold',['100'])[0]),
                int(query.get('offset',['0'])[0]),
                sort=query.get('sort',['size'])[0],
                q=query.get('q',[''])[0][:120],
            ))
        elif p.path == '/api/cache/inspect':
            from maintenance import inspect_cache
            self.reply(inspect_cache(d))
        elif p.path == '/api/cache/preview':
            from maintenance import preview_cache_file
            raw,mime,fname=preview_cache_file(d,query.get('scope',[''])[0],query.get('path',[''])[0],query.get('stage',[''])[0],query.get('drive',[''])[0])
            self.send_response(200);self.headers_common()
            self.send_header('Content-Type',mime)
            self.send_header('Content-Disposition',"inline; filename*=UTF-8''"+urllib.parse.quote(fname))
            self.send_header('Content-Length',str(len(raw)));self.end_headers()
            if self.command!='HEAD':self.wfile.write(raw)
        elif p.path == '/api/job/log':
            job = d.job(query.get('id', [''])[0])
            import job_logs
            raw = job_logs.read(d.state,job['id'])
            self.send_response(200)
            self.headers_common()
            self.send_header('Content-Type','text/plain; charset=utf-8')
            self.send_header('Content-Disposition','attachment; filename="download-'+job['id']+'.log"')
            self.send_header('Content-Length',str(len(raw)))
            self.end_headers()
            if self.command!='HEAD':self.wfile.write(raw)
        elif p.path == '/api/job':
            job = d.job(query.get('id', [''])[0])
            job.update(d.live_progress(job['id']))
            self.reply(job)
        elif p.path == '/api/reels/feed':
            import reels as reels_mod
            payload={'limit':query.get('limit',['12'])[0]}
            if query.get('folder',[''])[0]:payload['folder']=query['folder'][0]
            if query.get('media_type',[''])[0]:payload['media_type']=query['media_type'][0]
            if query.get('order',[''])[0]:payload['order']=query['order'][0]
            if 'seen' in query:payload['seen']=query['seen']
            self.reply(reels_mod.feed(d, payload))
        elif p.path == '/api/reels/folders':
            import reels as reels_mod
            self.reply(reels_mod.folder_tree(d))
        elif p.path == '/api/reels/settings':
            import reels as reels_mod
            self.reply({'settings':reels_mod.get_settings(d)})
        elif p.path == '/api/torrent':
            tid = query.get('id', [''])[0]
            torrents = d.rpc.call('torrent-get', {'ids': [tid], 'fields': ['hashString', 'name', 'files', 'fileStats', 'downloadDir', 'trackerStats', 'peersConnected', 'peersSendingToUs', 'peersGettingFromUs']}).get('torrents', [])
            if not torrents or not d.owned_torrent(torrents[0]):
                raise APIError('Torrent not found', 404)
            torrent=torrents[0]
            from cleaner import torrent_folder
            torrent['folder']=torrent_folder(d,torrent);self.reply(torrent)
        else:
            raise APIError('Not found', 404)

    def do_POST(self):
        self._audit_skip=False;self._audit_detail=None;self._audit_category=None
        try:
            self.post()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (APIError, ValueError, OSError, KeyError, TypeError) as exc:
            self.reply({'error': str(exc)}, getattr(exc, 'status', 400))
        except Exception:
            self.reply({'error': 'Unexpected server error; inspect the service journal'}, 500)

    def post(self):
        d = self.desk
        path = urllib.parse.urlsplit(self.path).path
        origin = self.headers.get('Origin')
        if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get('Host'):
            self.close_connection = True
            raise APIError('Cross-origin request refused', 403)
        if path=='/api/files/upload' and self.headers.get('Content-Type','').split(';')[0].strip()=='application/octet-stream':
            # Authenticate before accepting a bounded binary body. Never hold desk/file
            # locks while waiting for the browser to send bytes over a slow connection.
            from storage_tools import upload,UPLOAD_CHUNK_BYTES
            keep_alive=not self.close_connection
            self.close_connection=True  # Rejected/unread bodies must not become the next request.
            self.require_session(mutation=True)
            if d.get_setting('reboot_requested_at'):raise APIError('Scheduled reboot in progress; retry after reconnecting',409)
            if self.headers.get('Transfer-Encoding'):raise APIError('Upload requires a fixed Content-Length',400)
            lengths=self.headers.get_all('Content-Length',[])
            if len(lengths)!=1 or not lengths[0].isdigit():raise APIError('Upload requires a valid Content-Length',411)
            length=int(lengths[0])
            if not 0<length<=UPLOAD_CHUNK_BYTES:raise APIError('Upload chunk is empty or too large',413)
            key=self.headers.get('X-Zedair-Upload','');offset=self.headers.get('X-Zedair-Offset','')
            if not re.fullmatch(r'[0-9a-f]{32}',key) or not re.fullmatch(r'\d{1,16}',offset):raise APIError('Invalid upload id or offset',400)
            block=self.rfile.read(length)
            if len(block)!=length:raise APIError('Upload interrupted before the complete chunk arrived',400)
            self.close_connection=not keep_alive
            self.reply(upload(d,{'action':'chunk','id':key,'offset':int(offset)},block=block));return
        data = self.read_json()
        if path in ('/api/setup', '/api/login'):
            d.throttle(self.client_address[0])
            username, password = data.get('username', ''), data.get('password', '')
            if not isinstance(username, str) or not isinstance(password, str) or len(password) > 512:
                raise APIError('Invalid credentials')
            with d.lock:
                admin = d.rows('SELECT * FROM admin')
                if path.endswith('setup'):
                    if admin:
                        raise APIError('Administrator already exists', 409)
                    supplied = data.get('setup_key', '')
                    if not isinstance(supplied, str) or not hmac.compare_digest(digest(supplied), d.config.get('setup_key_hash', '')):
                        raise APIError('Incorrect installation setup key', 403)
                    if not re.fullmatch(r'[A-Za-z0-9_.-]{3,64}', username) or len(password) < 12:
                        raise APIError('Use a 3–64 character username and a password of at least 12 characters')
                    d.write('INSERT INTO admin VALUES (1,?,?)', (username, password_hash(password)))
                elif not admin or username != admin[0]['username'] or not password_ok(password, admin[0]['password']):
                    raise APIError('Incorrect username or password', 401)
            token, csrf = d.new_session()
            self._audit_detail='Initial administrator account created' if path.endswith('setup') else 'Web session signed in'
            self._audit_category='system'
            self.reply({'ok': True, 'csrf': csrf}, cookie=token)
            return
        session = self.require_session(mutation=True)
        if path == '/api/logout':
            d.write('DELETE FROM sessions WHERE token=?', (session['token'],))
            self._audit_detail='Web session signed out';self._audit_category='system'
            self.reply({'ok': True}, cookie='')
            return
        if path == '/api/password':
            admin_rows = d.rows('SELECT * FROM admin')
            if not admin_rows:
                raise APIError('Complete initial administrator setup first', 400)
            admin = admin_rows[0]
            if not password_ok(data.get('old', ''), admin['password']):
                raise APIError('Current password is incorrect', 403)
            password = data.get('password', '')
            if not isinstance(password, str) or not 12 <= len(password) <= 512:
                raise APIError('Password must contain 12–512 characters')
            d.write('UPDATE admin SET password=?', (password_hash(password),))
            d.write('DELETE FROM sessions')
            self._audit_detail='Administrator password updated';self._audit_category='system'
            self.reply({'ok': True}, cookie='')
            return
        if d.get_setting('reboot_requested_at') and path not in ('/api/logout',):raise APIError('Scheduled reboot in progress; retry after reconnecting',409)
        if path == '/api/plugins':
            import ytdlp_plugins
            act=data.get('action','list')
            if act in ('list','inspect','match'):self._audit_skip=True
            else:self._audit_detail=f"Plugin {act}: {data.get('name') or data.get('id','')}";self._audit_category='system'
            self.reply(ytdlp_plugins.manage(d.state,data));return
        if path == '/api/remotes/serve':
            if data.get('action')=='stop':d.remote_servers.close();self.reply(d.remote_servers.public())
            else:self.reply(d.remote_servers.start(data))
            return
        if path == '/api/remotes/import':
            self._audit_skip=True;self.reply(d.remotes.import_config(data));return
        if path == '/api/remotes/copy':
            d.remotes.target(data.get('remote'),data.get('path',''));d.remotes.target(data.get('target_remote'),data.get('target_path',''))
            self.reply(d.tasks.submit('remote-copy',lambda job:d.remotes.copy(job,data)));return
        if path == '/api/remotes/delete':
            self.reply(d.remotes.delete(data.get('remote'),data.get('confirm')));return
        if path == '/api/remotes/mkdir':
            self.reply(d.remotes.mkdir(data.get('remote'),data.get('path','')));return
        if path == '/api/remotes/configure':
            self.reply(d.remotes.configure(data));return
        if path == '/api/schedules':
            from schedules import save
            res=save(d,data)
            self._audit_detail=f"Saved {data.get('kind','')} schedule ({'enabled' if data.get('enabled') else 'disabled'})"
            self._audit_category='backups' if data.get('kind')=='backup' else 'system'
            self.reply(res);return
        if path == '/api/backups/start':
            from schedules import backup_options
            from backups import backup
            options=backup_options(d,data)
            with d.lock,d.tasks.lock:
                if any(j['kind']=='backup' and j['status'] in ('queued','running') for j in d.tasks.jobs.values()):
                    raise APIError('A backup is already queued or running',409)
                result=d.tasks.submit('backup',lambda job:backup(d,job,options))
            self._audit_detail=f"Queued backup → {options['remote']}:{options.get('path','') or '/'} ({options['scope']}, {options['archive_format']})"
            self._audit_category='backups'
            self.reply(result);return
        if path == '/api/tasks/stop':
            if data.get('kind')=='download':d.job_action(data.get('id'),'pause')
            else:d.tasks.cancel(data.get('id'))
            self.reply({'ok':True});return
        if path == '/api/activity/clear':
            if data.get('confirm') is not True:raise APIError('Confirm clearing the activity journal')
            d.write('DELETE FROM activity');self.reply({'ok':True});return
        if path == '/api/cleaner/scan':
            import cleaner
            self._audit_skip=True;self.reply(cleaner.start(d,data.get('mode'),drive=data.get('drive','')));return
        if path == '/api/cleaner/delete':
            import cleaner
            self._audit_skip=True;self.reply(d.tasks.submit('cleaner-delete',lambda job:cleaner.remove(d,data,job)));return
        if path == '/api/duplicates/scan':
            from storage_tools import duplicates
            self._audit_skip=True;self.reply(d.tasks.submit('duplicates',lambda job:duplicates(d,job)));return
        if path == '/api/duplicates/delete':
            from storage_tools import start_duplicate_delete
            self._audit_skip=True;self.reply(start_duplicate_delete(d,data));return
        if path == '/api/files/delete':
            from storage_tools import delete_batch
            res=delete_batch(d,data);self._audit_skip=True;self.reply(res);return
        if path == '/api/files/upload':
            from storage_tools import upload
            self._audit_skip=True;self.reply(upload(d,data));return
        if path == '/api/folders/cover':
            from storage_tools import set_cover
            self._audit_skip=True;self.reply(set_cover(d,data));return
        if path == '/api/thumbnails/scan':
            from storage_tools import scan_thumbnails
            self._audit_skip=True;self.reply(d.tasks.submit('thumbnails',lambda job:scan_thumbnails(d,job)));return
        if path == '/api/profiles':
            self.reply(d.add_profile(data));return
        if path == '/api/jobs':
            res=d.add_jobs(data, include_jobs=True)
            target=(str(data.get('remote'))+':'+(str(data.get('remote_path') or '') or '/')) if data.get('remote') else (res.get('destination') or ('External Storage/'+(str(data.get('folder') or '').strip() or 'Auto')))
            self._audit_detail=f"Queued {len(res['ids'])} download(s) → {target}"
            self._audit_category='downloads'
            self.reply(res)
            return
        if path == '/api/profiles/retry':
            job=d.job(data.get('id'));limit=data.get('scroll_limit')
            if not job.get('profile_mode') or job['status'] not in ('paused','error','blocked'):raise APIError('This profile cannot be retried now')
            if type(limit) is not int or not 10<=limit<=10000:raise APIError('Scroll limit must be between 10 and 10,000')
            d.update_job(job['id'],scroll_limit=limit);d.job_action(job['id'],'retry');self._audit_skip=True
        elif path == '/api/job/action':
            d.job_action(data.get('id'), data.get('action'));self._audit_skip=True
        elif path == '/api/history/clear':
            with d.lock:
                scope,params=d.queue_scope(data)
                busy_set=set(d.workers)|set(d.processes)
                rows=d.rows("SELECT id FROM jobs WHERE status IN ('done','cancelled')"+scope,params)
                clear_ids=[r['id'] for r in rows if r['id'] not in busy_set]
                if clear_ids:
                    d._batch_queue_op([{'id':jid} for jid in clear_ids],'remove',summary_label='history cleared')
            self._audit_skip=True
        elif path == '/api/files/manage':
            from fileops import manage_batch
            self.reply(manage_batch(d,data));return
        elif path == '/api/folders/rename':
            from fileops import rename_folder
            res=rename_folder(d,data);self._audit_skip=True;self.reply(res);return
        elif path == '/api/folders/inspect':
            from fileops import inspect_folder
            self._audit_skip=True;self.reply(inspect_folder(d,data));return
        elif path == '/api/file/manage':
            from fileops import manage
            self.reply(manage(d,data));return
        elif path == '/api/folders/delete':
            from fileops import delete_folder
            delete_folder(d,data)
        elif path == '/api/folders':
            d.destination(data.get('path', ''), create=True, drive=data.get('drive', ''))
            self._audit_detail='Created folder: '+(data.get('path','') or 'Root')
            self._audit_category='storage'
        elif path == '/api/drives/settings':
            import storage_drives
            res=storage_drives.save_drive_settings(d,data)
            self._audit_detail=f"Updated drive settings (default: {res['default_drive']}, failover: {'on' if res['drive_failover'] else 'off'})"
            self._audit_category='storage'
            self.reply(res);return
        elif path == '/api/hold':
            held=bool(data.get('hold'))
            d.set_setting('hold', held)
            self._audit_detail='Queue hold enabled' if held else 'Queue resumed'
            self._audit_category='downloads'
        elif path == '/api/settings':
            prior_memory=d.get_setting('torrent_memory_mib',1024)
            values=engine_settings.checked(data)
            for key,(lo,hi) in engine_settings.TRANSFER_RANGES.items():
                if key not in data:continue
                value=float(data[key]) if key=='seed_ratio' else int(data[key])
                if isinstance(data[key],bool) or not lo<=value<=hi:raise APIError(f'{key} must be between {lo} and {hi}')
                values[key]=value
            # Blank masked token means preserve; explicit clear is a separate flag.
            if values.get('telegram_bot_token')=='':values.pop('telegram_bot_token')
            if values.get('instagram_rapidapi_keys')=='':values.pop('instagram_rapidapi_keys')
            if data.get('clear_rapidapi_keys') is True:values['instagram_rapidapi_keys']=''
            if data.get('clear_telegram_token') is True:values['telegram_bot_token']=''
            if values:
                with d.lock:
                    d.db.executemany('INSERT OR REPLACE INTO settings VALUES (?,?)',[(k,json.dumps(v)) for k,v in values.items()])
                    d.db.commit()
                self._audit_detail='Updated settings: '+', '.join(sorted(values))
                self._audit_category='system'
            if 'instagram_cooldown_minutes' in values:instagram_policy.reconcile_instagram_cooldown(d)
            if 'simultaneous_downloads' in values:d.enforce_media_limit()
            if values.keys() & {'torrent_down_kib','torrent_up_kib','seed_ratio','torrent_concurrency','torrent_memory_mib','torrent_peers_global','torrent_peers_per_torrent'}:
                d.torrent_settings_dirty=True
            if 'torrent_memory_mib' in values and values['torrent_memory_mib']!=prior_memory:
                try:
                    result=subprocess.run(['/usr/bin/systemctl','--no-ask-password','start','--no-block','zedair-memory.service'],capture_output=True,text=True,timeout=10)
                    if result.returncode:raise APIError('Setting saved but systemd limit could not be applied. Run upgrade.sh to install memory controls.')
                except FileNotFoundError:
                    pass
        elif path=='/api/jobs/tab-action':
            tab=data.get('tab');op=data.get('action')
            predicates={'retrying':"(status='retry' OR (status IN ('queued','blocked') AND attempts>0))",'paused':"status='paused'",'error':"status='error'",'done':"status IN ('done','cancelled')"}
            if tab not in predicates or op not in ('pause','remove') or (op=='pause' and tab!='retrying'):raise APIError('Unsupported tab action')
            if op=='remove' and data.get('confirm') is not True:raise APIError('Confirm clearing queue entries')
            with d.lock:
                scope,params=d.queue_scope(data)
                rows=d.rows('SELECT id,status FROM jobs WHERE remove_requested=0 AND '+predicates[tab]+scope,params)
                d._batch_queue_op(rows, op, summary_label='tab '+tab)
            self._audit_skip=True;self.reply({'count':len(rows)});return
        elif path=='/api/threads/resume':
            if data.get('confirm') is not True:raise APIError('Confirm that account verification is complete')
            d.set_setting('threads_review_required',False)
            self.reply({'ok':True});return
        elif path=='/api/instagram/resume':
            if data.get('confirm') is not True:raise APIError('Confirm that account verification is complete')
            d.set_setting('instagram_review_required',False)

            self.reply({'ok':True});return
        elif path=='/api/jobs/selected':
            self._audit_skip=True;self.reply(d.selected_queue_action(data));return
        elif path in ('/api/jobs/pause-all','/api/jobs/pause-waiting','/api/jobs/start-all','/api/jobs/clear-waiting'):
            self._audit_skip=True;self.reply(d.queue_bulk_action(path.rsplit('/',1)[1],data));return
        elif path == '/api/jobs/retry-all':
            retried=skipped=0
            with d.lock:
                scope,params=d.queue_scope(data)
                chosen=[]
                for row in d.rows("SELECT id,status FROM jobs WHERE status='error' AND remove_requested=0"+scope,params):
                    if row['id'] in d.workers or row['id'] in d.processes:
                        skipped+=1;continue
                    chosen.append(row);retried+=1
                if chosen:
                    d._batch_queue_op(chosen, 'retry', summary_label='retry-all')
            self._audit_skip=True;self.reply({'ok':True,'retried':retried,'skipped':skipped});return
        elif path == '/api/instagram/stories':
            self.reply(d.add_stories(data));return
        elif path == '/api/telegram/test':
            if not d.get_setting('telegram_bot_token','') or not d.get_setting('telegram_chat_id',''):raise APIError('Save a Telegram bot token and group chat ID first')
            from notifications import format_test_message
            try:
                with d.lock:
                    d.notices.put_nowait((format_test_message(),None))
                    d.set_setting('telegram_last_result',{'pending':True})
            except queue.Full:raise APIError('Notification queue is full; try later')
            self._audit_detail='Queued Telegram test delivery';self._audit_category='system'
        elif path == '/api/cache/clear':
            from maintenance import clear_cache
            res=clear_cache(d,data)
            if res.get('removed'):self._audit_skip=True
            self.reply(res);return
        elif path == '/api/engines/update':
            raise APIError('GUI engine updates were removed. Use the terminal commands in Settings → Engines.',410)
        elif path == '/api/speedtest':
            if data.get('action')=='start':
                d.speedtest.start(accept_terms=data.get('accept_terms',False))
            elif data.get('action')=='cancel':
                d.speedtest.cancel()
            else:
                raise APIError('Unknown speed-test action')
        elif path == '/api/vpn/profile':
            import vpn as vpn_mod
            res=vpn_mod.save_profile(d,data)
            self._audit_detail='Updated VPN profiles'
            self._audit_category='system'
            self.reply({'ok':True,'result':res,'vpn':vpn_mod.full_status(d,refresh_geo=False)});return
        elif path == '/api/vpn/toggle':
            import vpn as vpn_mod
            res=vpn_mod.toggle(d,data)
            self._audit_detail='VPN enabled' if res.get('enabled') else 'VPN disabled'
            self._audit_category='system'
            self.reply({'ok':True,'vpn':res});return
        elif path == '/api/vpn/geo':
            import vpn as vpn_mod
            self.reply({'ok':True,'geo':vpn_mod.lookup_geo(d,force=True)});return
        elif path == '/api/vpn/speedtest':
            import vpn as vpn_mod
            act=data.get('action')
            if act=='start':
                st=vpn_mod.full_status(d,refresh_geo=False)
                if not st.get('enabled') or st.get('status')!='connected':
                    raise APIError('Enable and connect VPN before running a VPN connection speed check',409)
                d.speedtest.start(accept_terms=data.get('accept_terms',False),vpn_context=vpn_mod.speedtest_context(d))
            elif act=='cancel':
                d.speedtest.cancel()
            else:
                raise APIError('Unknown VPN speed-test action')
            self.reply({'ok':True,'speedtest':d.speedtest.snapshot()});return
        elif path == '/api/file/delete':
            d.delete_file(data);self._audit_skip=True
        elif path == '/api/reels/feed':
            import reels as reels_mod
            self._audit_skip=True;self.reply(reels_mod.feed(d, data));return
        elif path == '/api/reels/settings':
            import reels as reels_mod
            saved=reels_mod.save_settings(d, data)
            self._audit_detail='Updated Reels settings';self._audit_category='system'
            self.reply({'ok':True,'settings':saved});return
        elif path == '/api/reels/reindex':
            import reels as reels_mod
            res=reels_mod.reindex(d)
            self._audit_detail=f"Reindexed Reels catalog ({res.get('total',0)} items)";self._audit_category='storage'
            self.reply(res);return
        elif path == '/api/platforms':
            key = data.get('platform')
            values = platforms.validate_preferences(key,data.get('values'),safe_relative)
            saved = d.platform_settings()
            saved[key] = values
            d.set_setting('platforms',saved)
            self._audit_detail=f'Updated platform settings: {key}';self._audit_category='system'
        elif path == '/api/folder-rules':
            import folder_rules
            res = folder_rules.manage(d, data, safe_relative)
            if data.get('action') in ('save', 'delete'):
                self._audit_detail = f"Updated domain folder preset ({data.get('action')})"
                self._audit_category = 'storage'
            else:
                self._audit_skip = True
            self.reply(res);return
        elif path == '/api/cookies':
            with d.lock:
                platforms.save_cookies(d.state,data.get('slot'),data)
                from web_session import forget
                forget(d.state,data.get('slot'))
                if data.get('delete') is not True:
                    instagram_policy.session_replaced(d,data.get('slot'))
            self._audit_detail=('Deleted ' if data.get('delete') is True else 'Updated ')+'cookies: '+str(data.get('slot',''))
            self._audit_category='system'
        elif path == '/api/torrents':
            from torrent_add import add
            res=add(d,data)
            self._audit_detail='Added torrent to queue';self._audit_category='downloads'
            self.reply(res);return
        elif path == '/api/torrents/duplicate-dismiss':
            from torrent_add import dismiss
            self.reply(dismiss(d,data));return
        elif path == '/api/torrents/fresh-copy':
            from torrent_add import fresh_copy
            self.reply(fresh_copy(d,data));return
        elif path == '/api/torrents/remove-completed':
            self._audit_skip=True;self.reply(d.remove_completed_torrents(data));return
        elif path == '/api/torrent/action':
            action = data.get('action')
            if action == 'trackers':
                urls=data.get('trackers',[])
                if not isinstance(urls,list) or not 1<=len(urls)<=30:raise APIError('Provide 1–30 tracker URLs')
                for url in urls:
                    if not isinstance(url,str) or len(url)>2000 or any(ord(c)<32 for c in url):raise APIError('Invalid tracker URL')
                    parsed=urllib.parse.urlsplit(url)
                    if parsed.scheme not in ('http','https','udp') or not parsed.hostname or parsed.username or parsed.password:raise APIError('Use HTTP, HTTPS or UDP trackers')
                    validate_url(urllib.parse.urlunsplit(('https',parsed.netloc,parsed.path,parsed.query,'')))
            with d.file_lock:
                tid = data.get('id')
                items = d.rpc.call('torrent-get', {'ids': [tid], 'fields': ['hashString','downloadDir','files']}).get('torrents', [])
                if not items or not d.owned_torrent(items[0]):
                    raise APIError('Torrent not found', 404)
                if action == 'resume':
                    if d.get_setting('hold', False) or not d.storage()['ready']:
                        raise APIError('Resume the queue and connect External Storage first', 409)
                    d.rpc.call('torrent-start', {'ids': [tid]})
                elif action == 'pause':
                    d.rpc.call('torrent-stop', {'ids': [tid]})
                    d.set_setting('blocked_torrents', [x for x in d.get_setting('blocked_torrents', []) if x != tid])
                elif action == 'remove':
                    d.rpc.call('torrent-remove', {'ids': [tid], 'delete-local-data': False})
                    d.set_setting('blocked_torrents', [x for x in d.get_setting('blocked_torrents', []) if x != tid])
                elif action == 'files':
                    count = len(items[0].get('files', []))
                    wanted = data.get('wanted', [])
                    if not count:
                        raise APIError('Metadata is not available yet. Start the torrent briefly, then reopen Files.')
                    if not isinstance(wanted, list) or any(type(i) is not int or i < 0 or i >= count for i in wanted):
                        raise APIError('Invalid file selection')
                    unwanted = [i for i in range(count) if i not in wanted]
                    args = {'ids': [tid]}
                    # Empty lists mean ALL in Transmission, so omit them instead.
                    if wanted:
                        args['files-wanted'] = wanted
                    if unwanted:
                        args['files-unwanted'] = unwanted
                    d.rpc.call('torrent-set', args)
                elif action == 'trackers':
                    d.rpc.call('torrent-set',{'ids':[tid],'trackerAdd':list(dict.fromkeys(data.get('trackers',[])))})
                elif action == 'announce':
                    d.rpc.call('torrent-reannounce',{'ids':[tid]})
                elif action == 'verify':
                    if not d.storage()['ready'] or d.get_setting('hold', False):
                        raise APIError('Connect External Storage and resume the queue first', 409)
                    d.rpc.call('torrent-verify', {'ids': [tid]})
                else:
                    raise APIError('Unknown torrent action')
                self._audit_detail=f"Torrent {action}: {str(tid)[:12]}";self._audit_category='downloads'
        else:
            raise APIError('Not found', 404)
        self.reply({'ok': True})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(16)
        self.last_busy_notice=float('-inf')
        super().__init__(*args, **kwargs)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            # Best-effort explicit overload response; never block the accept loop.
            try:
                request.setblocking(False)
                request.send(b'HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nRetry-After: 2\r\nContent-Length: 0\r\n\r\n')
            except OSError:pass
            if time.monotonic()-self.last_busy_notice>=30:
                print('Web request capacity reached: 16 occupied connections; new requests receive 503. No worker was terminated.',flush=True)
                self.last_busy_notice=time.monotonic()
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', default='/etc/zedair/config.json')
    parser.add_argument('--port', type=int)
    parser.add_argument('--host')
    parser.add_argument('--strictPort', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--demo', action='store_true', help='Isolated preview; no download workers')
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    os.umask(0o077)
    desk = Desk(config)
    server = Server((args.host or config.get('host', '0.0.0.0'), args.port or config.get('port', 8787)), Handler)
    server.desk = desk
    if config.get('tls_cert'):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(config['tls_cert'], config['tls_key'])
        server.socket = context.wrap_socket(server.socket, server_side=True)
    if not args.demo:
        desk.start()
    def shutdown(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    print(f'ZDL listening on port {server.server_port}', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        desk.close()


if __name__ == '__main__':
    main()
