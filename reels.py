"""Standalone Instagram Reels-style media catalog, recursive filters, and feed sampler."""
import os
import random
import re
import time
import urllib.parse
from pathlib import Path

from storage_tools import created_timestamp_map, resolve_created

REELS_IMAGE = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.avif', '.bmp'}
REELS_VIDEO = {'.mp4', '.m4v', '.webm', '.ogv', '.mov', '.mkv'}
BROWSER_SAFE_VIDEO = {'.mp4', '.m4v', '.webm', '.ogv', '.mov'}
SETTINGS_KEY = 'reels_settings'
INDEXED_AT_KEY = 'reels_indexed_at'

DEFAULT_SETTINGS = {
    'scope': 'all',          # 'all' | 'selected'
    'folders': [],           # included folders (each recursively includes all nested subfolders)
    'exclude_folders': [],   # optional excluded folders/subtrees
    'media_type': 'all',     # 'all' | 'image' | 'video'
    'order': 'smart',        # 'smart' | 'recent' | 'random'
    'auto_advance_sec': 0,   # 0 (manual) | 3 | 5 | 8 | 12 | 20
    'video_end': 'loop',     # 'loop' | 'next'
    'default_muted': True,
    'fit': 'contain',        # 'contain' | 'cover'
    'preload_count': 2,      # 1..3 upcoming slides pre-cached
    'min_size_kb': 0,        # 0 | 20 | 100 | 500
    'browser_safe': True,    # skip .mkv/.avi when true
}


def ensure_schema(db):
    cols = {r[1] for r in db.execute('PRAGMA table_info(reels_media)')}
    if cols and 'drive' not in cols:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS reels_media_v32(
                drive TEXT NOT NULL DEFAULT 'primary',
                path TEXT NOT NULL,
                folder TEXT NOT NULL,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                ext TEXT NOT NULL,
                size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL,
                created REAL NOT NULL,
                PRIMARY KEY(drive, path)
            );
            INSERT OR REPLACE INTO reels_media_v32(drive, path, folder, name, kind, ext, size, mtime_ns, created)
            SELECT 'primary', path, folder, name, kind, ext, size, mtime_ns, created FROM reels_media;
            DROP TABLE reels_media;
            ALTER TABLE reels_media_v32 RENAME TO reels_media;
        ''')
    db.executescript('''
        CREATE TABLE IF NOT EXISTS reels_media(
            drive TEXT NOT NULL DEFAULT 'primary',
            path TEXT NOT NULL,
            folder TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            ext TEXT NOT NULL,
            size INTEGER NOT NULL,
            mtime_ns INTEGER NOT NULL,
            created REAL NOT NULL,
            PRIMARY KEY(drive, path)
        );
        CREATE INDEX IF NOT EXISTS idx_reels_folder_kind ON reels_media(folder, kind);
        CREATE INDEX IF NOT EXISTS idx_reels_drive_folder_kind ON reels_media(drive, folder, kind);
    ''')


def _safe_rel(raw):
    from server import safe_relative
    return safe_relative(raw)


def _folder_list(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError('Folders must be a list of relative directory names')
    seen = set()
    cleaned = []
    for item in raw[:200]:
        rel = _safe_rel(str(item or ''))
        if rel not in seen:
            seen.add(rel)
            cleaned.append(rel)
    return cleaned


def checked_settings(raw, current=None):
    if not isinstance(raw, dict):
        raise ValueError('Reels settings must be an object')
    merged = {**DEFAULT_SETTINGS, **(current or {}), **raw}
    scope = str(merged.get('scope', 'all')).strip().lower()
    if scope not in ('all', 'selected'):
        raise ValueError('Scope must be all or selected')
    media_type = str(merged.get('media_type', 'all')).strip().lower()
    if media_type not in ('all', 'image', 'video'):
        raise ValueError('Media type must be all, image, or video')
    order = str(merged.get('order', 'smart')).strip().lower()
    if order not in ('smart', 'recent', 'random'):
        raise ValueError('Order must be smart, recent, or random')
    video_end = str(merged.get('video_end', 'loop')).strip().lower()
    if video_end not in ('loop', 'next'):
        raise ValueError('Video finish behavior must be loop or next')
    fit = str(merged.get('fit', 'contain')).strip().lower()
    if fit not in ('contain', 'cover'):
        raise ValueError('Fit must be contain or cover')
    try:
        auto_sec = int(merged.get('auto_advance_sec', 0))
        preload = int(merged.get('preload_count', 2))
        min_kb = int(merged.get('min_size_kb', 0))
    except (TypeError, ValueError):
        raise ValueError('Invalid numeric option in Reels settings')
    if auto_sec not in (0, 3, 5, 8, 12, 20):
        raise ValueError('Auto-advance interval must be 0, 3, 5, 8, 12, or 20 seconds')
    if not 1 <= preload <= 3:
        raise ValueError('Preload count must be between 1 and 3')
    if min_kb not in (0, 50, 250, 1024):
        raise ValueError('Minimum size must be 0, 50, 250, or 1024 KiB')
    return {
        'scope': scope,
        'folders': _folder_list(merged.get('folders', [])),
        'exclude_folders': _folder_list(merged.get('exclude_folders', [])),
        'media_type': media_type,
        'order': order,
        'auto_advance_sec': auto_sec,
        'video_end': video_end,
        'default_muted': bool(merged.get('default_muted', merged.get('muted', True))),
        'fit': fit,
        'preload_count': preload,
        'min_size_kb': min_kb,
        'browser_safe': bool(merged.get('browser_safe', True)),
    }


def get_settings(desk):
    saved = desk.get_setting(SETTINGS_KEY, {})
    if not isinstance(saved, dict):
        saved = {}
    try:
        return checked_settings(saved)
    except ValueError:
        return dict(DEFAULT_SETTINGS)


def save_settings(desk, raw):
    validated = checked_settings(raw, current=get_settings(desk))
    desk.set_setting(SETTINGS_KEY, validated)
    return validated


def classify(suffix):
    ext = suffix.lower()
    if ext in REELS_IMAGE:
        return 'image', ext
    if ext in REELS_VIDEO:
        return 'video', ext
    return '', ext


def _reserved_set(desk):
    try:
        return {
            (r.get('resolved_drive') or r.get('drive') or 'primary', r['folder'], r['subdir'], r['target'])
            for r in desk.rows('SELECT p.target,j.folder,j.subdir,j.drive,j.resolved_drive FROM published p JOIN jobs j ON p.job=j.id WHERE p.complete=0')
        }
    except Exception:
        return set()


def _reserved_paths(desk):
    out = set()
    for drive_id, folder, subdir, target in _reserved_set(desk):
        parts = [p for p in (folder, subdir, target) if p]
        out.add((drive_id, '/'.join(parts)))
    return out


def upsert_file(desk, abs_path, downloaded_ts=None, drive=''):
    """Incrementally index or update one published/moved file in reels_media."""
    p = Path(abs_path)
    kind, ext = classify(p.suffix)
    if not kind or not p.is_file() or p.is_symlink() or p.name.startswith('.'):
        return
    spec = desk.find_drive_for_path(p) if (not drive and hasattr(desk, 'find_drive_for_path')) else (desk.resolve_drive(drive) if hasattr(desk, 'resolve_drive') else None)
    drive_id = spec.id if spec else (drive or 'primary')
    drive_root = spec.root if spec else desk.root
    try:
        rel = p.relative_to(drive_root).as_posix()
        st = p.stat()
    except (ValueError, OSError):
        return
    if any(part.startswith('.') for part in rel.split('/')):
        return
    folder = p.parent.relative_to(drive_root).as_posix()
    folder = '' if folder == '.' else folder
    created = float(downloaded_ts if downloaded_ts is not None else (getattr(st, 'st_birthtime', None) or st.st_mtime))
    with desk.lock:
        ensure_schema(desk.db)
        desk.db.execute(
            'INSERT OR REPLACE INTO reels_media(drive,path,folder,name,kind,ext,size,mtime_ns,created) VALUES(?,?,?,?,?,?,?,?,?)',
            (drive_id, rel, folder, p.name, kind, ext, st.st_size, st.st_mtime_ns, created),
        )
        desk.db.commit()


def remove_path(desk, rel_path, drive='primary'):
    clean = str(rel_path or '').strip().replace('\\', '/')
    if not clean:
        return
    with desk.lock:
        ensure_schema(desk.db)
        desk.db.execute('DELETE FROM reels_media WHERE drive=? AND path=?', (drive or 'primary', clean))
        desk.db.commit()


def remove_paths(desk, items):
    clean_items = [
        (d or 'primary', str(p or '').strip().replace('\\', '/'))
        for d, p in (items or [])
        if str(p or '').strip()
    ]
    if not clean_items:
        return
    with desk.lock:
        ensure_schema(desk.db)
        desk.db.executemany('DELETE FROM reels_media WHERE drive=? AND path=?', clean_items)
        desk.db.commit()


def remove_folder_prefix(desk, prefix, drive='primary'):
    clean = str(prefix or '').strip().strip('/')
    if not clean:
        return
    with desk.lock:
        ensure_schema(desk.db)
        desk.db.execute(
            "DELETE FROM reels_media WHERE drive=? AND (folder=? OR folder LIKE ? ESCAPE '\\')",
            (drive or 'primary', clean, _like_prefix(clean)),
        )
        desk.db.commit()


def rename_folder_prefix(desk, old_prefix, new_prefix, drive='primary'):
    old = str(old_prefix or '').strip('/')
    new = str(new_prefix or '').strip('/')
    if not old or not new:
        return
    d_id = drive or 'primary'
    with desk.lock:
        ensure_schema(desk.db)
        rows = desk.db.execute(
            "SELECT path,folder,name FROM reels_media WHERE drive=? AND (folder=? OR folder LIKE ? ESCAPE '\\')",
            (d_id, old, _like_prefix(old)),
        ).fetchall()
        for r in rows:
            nf = new + r['folder'][len(old):]
            np = f"{nf}/{r['name']}" if nf else r['name']
            desk.db.execute('UPDATE reels_media SET path=?, folder=? WHERE drive=? AND path=?', (np, nf, d_id, r['path']))
        desk.db.commit()


def reindex(desk):
    """Scan all ready External Storage drives safely and refresh reels_media catalog."""
    roots = desk.ready_roots() if hasattr(desk, 'ready_roots') else [('primary', 'Primary Drive', desk.root)]
    if not roots:
        st_info = desk.storage(reserve=False)
        return {'ready': False, 'reason': st_info.get('reason', 'External Storage is unavailable'), 'total': 0, 'images': 0, 'videos': 0, 'indexed_at': 0}

    reserved = _reserved_paths(desk)
    dates_map = created_timestamp_map(desk)
    rows = []
    images = 0
    videos = 0

    for drive_id, _, drive_root in roots:
        for current, dirs, names in os.walk(drive_root, followlinks=False):
            cur_path = Path(current)
            dirs[:] = sorted(
                n for n in dirs
                if not n.startswith('.') and not (cur_path / n).is_symlink() and not os.path.ismount(cur_path / n)
            )
            folder = cur_path.relative_to(drive_root).as_posix()
            folder = '' if folder == '.' else folder
            for name in sorted(names):
                if name.startswith('.'):
                    continue
                item = cur_path / name
                if item.is_symlink():
                    continue
                kind, ext = classify(item.suffix)
                if not kind:
                    continue
                rel = f'{folder}/{name}' if folder else name
                if (drive_id, rel) in reserved:
                    continue
                try:
                    st = item.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not os.path.isfile(item) or st.st_size <= 0:
                    continue
                created = resolve_created(item, st, dates_map, drive_root, drive_id=drive_id)
                rows.append((drive_id, rel, folder, name, kind, ext, st.st_size, st.st_mtime_ns, created))
                if kind == 'image':
                    images += 1
                else:
                    videos += 1

    now_ts = time.time()
    with desk.lock:
        ensure_schema(desk.db)
        desk.db.execute('DELETE FROM reels_media')
        desk.db.executemany(
            'INSERT INTO reels_media(drive,path,folder,name,kind,ext,size,mtime_ns,created) VALUES(?,?,?,?,?,?,?,?,?)',
            rows,
        )
        desk.db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (INDEXED_AT_KEY, str(now_ts)))
        desk.db.commit()

    return {'ready': True, 'total': len(rows), 'images': images, 'videos': videos, 'indexed_at': now_ts}


def ensure_indexed(desk):
    ensure_schema(desk.db)
    ts = desk.get_setting(INDEXED_AT_KEY, 0)
    try:
        has_ts = float(ts) > 0
    except (TypeError, ValueError):
        has_ts = False
    if not has_ts:
        return reindex(desk)
    counts = desk.rows("SELECT kind, COUNT(*) AS c FROM reels_media GROUP BY kind")
    by_kind = {r['kind']: r['c'] for r in counts}
    imgs = by_kind.get('image', 0)
    vids = by_kind.get('video', 0)
    return {'ready': bool(desk.storage(reserve=False).get('ready')), 'total': imgs + vids, 'images': imgs, 'videos': vids, 'indexed_at': float(ts)}


def _like_prefix(folder):
    escaped = folder.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return escaped + '/%'


def folder_tree(desk):
    """Return every indexed folder across ready drives and recursive media counts (SQLite-backed)."""
    summary = ensure_indexed(desk)
    roots = desk.ready_roots() if hasattr(desk, 'ready_roots') else [('primary', 'Primary Drive', desk.root)]
    if not summary.get('ready') or not roots:
        return {**summary, 'folders': []}

    all_dirs = {''}
    direct = {}
    rows = desk.rows('SELECT folder, kind, COUNT(*) AS c FROM reels_media GROUP BY folder, kind')
    for r in rows:
        f = r['folder']
        if f:
            acc = ''
            for part in f.split('/'):
                acc = f'{acc}/{part}' if acc else part
                all_dirs.add(acc)
        slot = direct.setdefault(f, {'image': 0, 'video': 0})
        slot[r['kind']] = r['c']

    # Roll up counts recursively from child folders into ancestors.
    recursive = {d: {'image': 0, 'video': 0} for d in all_dirs}
    for folder, cnts in direct.items():
        parts = folder.split('/') if folder else []
        ancestors = ['']
        acc = ''
        for p in parts:
            acc = f'{acc}/{p}' if acc else p
            ancestors.append(acc)
        for anc in ancestors:
            if anc in recursive:
                recursive[anc]['image'] += cnts.get('image', 0)
                recursive[anc]['video'] += cnts.get('video', 0)

    items = []
    for rel in sorted(all_dirs, key=lambda x: (x.casefold(), x)):
        if rel == '':
            continue
        d_cnt = direct.get(rel, {'image': 0, 'video': 0})
        r_cnt = recursive.get(rel, {'image': 0, 'video': 0})
        items.append({
            'path': rel,
            'name': rel.split('/')[-1],
            'depth': rel.count('/'),
            'direct_images': d_cnt['image'],
            'direct_videos': d_cnt['video'],
            'images': r_cnt['image'],
            'videos': r_cnt['video'],
            'total': r_cnt['image'] + r_cnt['video'],
        })
    return {**summary, 'folders': items}


def _build_where(cfg, folder_override=None):
    clauses = []
    params = []

    if folder_override is not None and folder_override != '':
        f = _safe_rel(folder_override)
        clauses.append("(folder = ? OR folder LIKE ? ESCAPE '\\')")
        params.extend([f, _like_prefix(f)])
    elif cfg['scope'] == 'selected':
        folders = cfg.get('folders') or []
        if not folders:
            return '0=1', []
        if '' not in folders:
            sub = []
            for f in folders:
                sub.append("(folder = ? OR folder LIKE ? ESCAPE '\\')")
                params.extend([f, _like_prefix(f)])
            clauses.append('(' + ' OR '.join(sub) + ')')

    for ex in cfg.get('exclude_folders') or []:
        if ex == '':
            continue
        if folder_override and (folder_override == ex or ex.startswith(folder_override + '/')):
            pass
        clauses.append("NOT (folder = ? OR folder LIKE ? ESCAPE '\\')")
        params.extend([ex, _like_prefix(ex)])

    if cfg['media_type'] == 'image':
        clauses.append("kind = 'image'")
    elif cfg['media_type'] == 'video':
        clauses.append("kind = 'video'")

    if cfg['min_size_kb'] > 0:
        clauses.append('size >= ?')
        params.append(cfg['min_size_kb'] * 1024)

    if cfg.get('browser_safe', True):
        placeholders = ','.join('?' for _ in BROWSER_SAFE_VIDEO)
        clauses.append(f"(kind = 'image' OR ext IN ({placeholders}))")
        params.extend(sorted(BROWSER_SAFE_VIDEO))

    return (' AND '.join(clauses) if clauses else '1=1'), params


def _preview_url(rel, stamp, drive='primary'):
    q = f"/api/preview?path={urllib.parse.quote(rel, safe='/')}&v={urllib.parse.quote(stamp)}"
    return q if not drive or drive == 'primary' else f"{q}&drive={urllib.parse.quote(drive)}"


def _download_url(rel, drive='primary'):
    q = f"/api/file?path={urllib.parse.quote(rel, safe='/')}"
    return q if not drive or drive == 'primary' else f"{q}&drive={urllib.parse.quote(drive)}"


def feed(desk, data=None):
    """Return a randomized batch of matching media items using indexed queries."""
    data = data or {}
    ensure_indexed(desk)
    cfg = get_settings(desk)
    overrides = {}
    if data.get('media_type') is not None:
        overrides['media_type'] = data['media_type']
    if data.get('order') is not None:
        overrides['order'] = data['order']
    if data.get('browser_safe') is not None:
        overrides['browser_safe'] = data['browser_safe']
    if data.get('min_size_kb') is not None:
        overrides['min_size_kb'] = data['min_size_kb']
    if overrides:
        cfg = checked_settings({**cfg, **overrides}, current=cfg)
    folder_override = None
    if data.get('folder') not in (None, ''):
        folder_override = _safe_rel(str(data['folder']))

    try:
        limit = max(1, min(30, int(data.get('limit', 12))))
    except (TypeError, ValueError):
        raise ValueError('Invalid feed limit')

    seen = set()
    raw_seen = data.get('seen') or []
    if isinstance(raw_seen, list):
        seen = {str(x) for x in raw_seen[:2000]}

    where_sql, params = _build_where(cfg, folder_override=folder_override)
    rows = desk.rows(f'SELECT drive, path, folder, name, kind, ext, size, mtime_ns, created FROM reels_media WHERE {where_sql}', tuple(params))

    ready_ids = {d_id for d_id, _, _ in desk.ready_roots()} if hasattr(desk, 'ready_roots') else {'primary'}
    reserved = _reserved_paths(desk)
    pool = [dict(r) for r in rows if (r.get('drive') or 'primary') in ready_ids and (r.get('drive') or 'primary', r['path']) not in reserved]
    total_matching = len(pool)
    if not pool:
        return {'items': [], 'total': 0, 'cycled': False, 'settings': cfg}

    item_key = lambda r: f"{r.get('drive') or 'primary'}::{r['path']}"
    unseen = [r for r in pool if item_key(r) not in seen and r['path'] not in seen]
    cycled = False
    rng = random.SystemRandom()

    def pick(candidates, count):
        if not candidates or count <= 0:
            return []
        if len(candidates) <= count:
            out = list(candidates)
            rng.shuffle(out)
            return out
        if cfg['order'] == 'recent':
            ordered = sorted(candidates, key=lambda x: x['created'], reverse=True)
            # Sample mostly from newer downloads while mixing across the catalog.
            top_k = max(count * 3, len(ordered) // 3)
            head = ordered[:top_k]
            rng.shuffle(head)
            return head[:count]
        return rng.sample(candidates, count)

    chosen = pick(unseen, limit)
    if len(chosen) < limit:
        cycled = True
        picked_keys = {item_key(c) for c in chosen}
        remainder = [r for r in pool if item_key(r) not in picked_keys]
        chosen.extend(pick(remainder, limit - len(chosen)))

    items = []
    for r in chosen:
        stamp = f"{r['size']}:{r['mtime_ns']}"
        drive_id = r.get('drive') or 'primary'
        items.append({
            'drive': drive_id,
            'path': r['path'],
            'folder': r['folder'],
            'name': r['name'],
            'kind': r['kind'],
            'ext': r['ext'],
            'size': r['size'],
            'stamp': stamp,
            'created': r['created'],
            'url': _preview_url(r['path'], stamp, drive=drive_id),
            'download_url': _download_url(r['path'], drive=drive_id),
        })
    return {'items': items, 'total': total_matching, 'cycled': cycled, 'settings': cfg}
