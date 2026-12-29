"""Multi-drive storage registry, UUID health verification, and overflow failover."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

DRIVE_ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,31}$')


@dataclass(frozen=True)
class DriveSpec:
    id: str
    label: str
    mount: Path
    root: Path
    uuid: str = ''
    fstype: str = 'exfat'
    require_mount: bool = True


def _valid_drive_id(raw, fallback='primary'):
    val = str(raw or '').strip().lower()
    if not val:
        return fallback
    if not DRIVE_ID_RE.fullmatch(val):
        raise ValueError(f'Invalid drive identifier: {raw}')
    return val


def normalize_drives(config):
    """Build deterministic DriveSpec list from legacy or multi-drive config.json."""
    raw_list = config.get('drives')
    specs = []
    seen_ids = set()
    seen_mounts = []

    if isinstance(raw_list, list) and raw_list:
        entries = raw_list
    else:
        entries = [{
            'id': 'primary',
            'label': config.get('drive_label', 'Primary Drive'),
            'mount': config['mount'],
            'uuid': config.get('ssd_uuid', ''),
            'fstype': config.get('fstype', 'exfat'),
            'require_mount': config.get('require_mount', True),
        }]

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict) or not entry.get('mount'):
            continue
        did = _valid_drive_id(entry.get('id'), fallback='primary' if idx == 0 else f'drive-{idx + 1}')
        if did in seen_ids:
            raise ValueError(f'Duplicate drive id in configuration: {did}')
        mount = Path(entry['mount']).resolve()
        for existing in seen_mounts:
            if mount == existing or mount.is_relative_to(existing) or existing.is_relative_to(mount):
                raise ValueError(f'Drive mount points cannot overlap: {mount}')
        seen_ids.add(did)
        seen_mounts.append(mount)
        label = str(entry.get('label') or ('Primary Drive' if did == 'primary' else did)).strip()[:64] or did
        specs.append(DriveSpec(
            id=did,
            label=label,
            mount=mount,
            root=mount / 'Zedair',
            uuid=str(entry.get('uuid') or '').strip(),
            fstype=str(entry.get('fstype') or 'exfat').strip().lower() or 'exfat',
            require_mount=bool(entry.get('require_mount', config.get('require_mount', True))),
        ))

    if not specs:
        mount = Path(config['mount']).resolve()
        specs.append(DriveSpec(
            id='primary',
            label='Primary Drive',
            mount=mount,
            root=mount / 'Zedair',
            uuid=str(config.get('ssd_uuid') or ''),
            require_mount=bool(config.get('require_mount', True)),
        ))
    return specs


def ensure_schema(db):
    """Add additive multi-drive columns and composite keys cleanly across restarts."""
    job_cols = {r[1] for r in db.execute('PRAGMA table_info(jobs)')}
    if 'drive' not in job_cols:
        db.execute("ALTER TABLE jobs ADD COLUMN drive TEXT DEFAULT ''")
    if 'resolved_drive' not in job_cols:
        db.execute("ALTER TABLE jobs ADD COLUMN resolved_drive TEXT DEFAULT ''")

    fd_cols = {r[1] for r in db.execute('PRAGMA table_info(file_dates)')}
    if fd_cols and 'drive' not in fd_cols:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS file_dates_v32(
                drive TEXT NOT NULL DEFAULT 'primary',
                folder TEXT,
                name TEXT,
                size INTEGER,
                mtime_ns INTEGER,
                downloaded REAL,
                PRIMARY KEY(drive, folder, name)
            );
            INSERT OR REPLACE INTO file_dates_v32(drive, folder, name, size, mtime_ns, downloaded)
            SELECT 'primary', folder, name, size, mtime_ns, downloaded FROM file_dates;
            DROP TABLE file_dates;
            ALTER TABLE file_dates_v32 RENAME TO file_dates;
        ''')

    cov_cols = {r[1] for r in db.execute('PRAGMA table_info(covers)')}
    if cov_cols and 'drive' not in cov_cols:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS covers_v32(
                drive TEXT NOT NULL DEFAULT 'primary',
                folder TEXT,
                name TEXT,
                PRIMARY KEY(drive, folder)
            );
            INSERT OR REPLACE INTO covers_v32(drive, folder, name)
            SELECT 'primary', folder, name FROM covers;
            DROP TABLE covers;
            ALTER TABLE covers_v32 RENAME TO covers;
        ''')

    reels_cols = {r[1] for r in db.execute('PRAGMA table_info(reels_media)')}
    if reels_cols and 'drive' not in reels_cols:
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
            CREATE INDEX IF NOT EXISTS idx_reels_folder_kind ON reels_media(folder, kind);
            CREATE INDEX IF NOT EXISTS idx_reels_drive_folder_kind ON reels_media(drive, folder, kind);
        ''')
    db.commit()


def _drive_prefs(desk):
    raw = desk.get_setting('drive_prefs', {})
    return raw if isinstance(raw, dict) else {}


def _priority_list(desk):
    raw = desk.get_setting('drive_priority', [])
    return [str(x) for x in raw] if isinstance(raw, list) else []


def default_drive_id(desk):
    drives = getattr(desk, 'drives_list', None) or normalize_drives(desk.config)
    ids = {d.id for d in drives}
    saved = str(desk.get_setting('default_drive', '') or '').strip()
    if saved in ids:
        prefs = _drive_prefs(desk).get(saved, {})
        if prefs.get('enabled', True) is not False:
            return saved
    if 'primary' in ids:
        return 'primary'
    return drives[0].id


def failover_enabled(desk):
    return bool(desk.get_setting('drive_failover', True))


def ordered_drives(desk):
    drives = getattr(desk, 'drives_list', None) or normalize_drives(desk.config)
    by_id = {d.id: d for d in drives}
    order = []
    seen = set()
    for did in _priority_list(desk):
        if did in by_id and did not in seen:
            order.append(by_id[did])
            seen.add(did)
    for d in drives:
        if d.id not in seen:
            order.append(d)
            seen.add(d.id)
    return order


def resolve_drive(desk, drive_id=None):
    from server import APIError
    drives = getattr(desk, 'drives_list', None) or normalize_drives(desk.config)
    by_id = {d.id: d for d in drives}
    if drive_id is None or drive_id == '':
        return by_id.get('primary') or drives[0]
    key = str(drive_id).strip()
    if key not in by_id:
        raise APIError(f'Unknown storage drive: {key}', 404)
    return by_id[key]


def find_drive_for_path(desk, path):
    try:
        resolved = Path(path).resolve()
    except OSError:
        return None
    for d in (getattr(desk, 'drives_list', None) or normalize_drives(desk.config)):
        try:
            if resolved == d.root.resolve() or resolved.is_relative_to(d.root.resolve()):
                return d
        except OSError:
            continue
    return None


def drive_status(desk, drive_id=None, reserve=True, min_free_bytes=0, _ctx=None):
    d = resolve_drive(desk, drive_id)
    if _ctx is not None:
        prefs = (_ctx['prefs'] or {}).get(d.id, {})
        default_id = _ctx['default_id']
        fallback_reserve = _ctx['reserve_gib']
        drive_count = _ctx['drive_count']
    else:
        prefs = _drive_prefs(desk).get(d.id, {})
        default_id = default_drive_id(desk)
        fallback_reserve = int(desk.get_setting('reserve_gib', 5))
        drive_count = len(ordered_drives(desk))
    label = str(prefs.get('label') or d.label).strip()[:64] or d.label
    enabled = prefs.get('enabled', True) is not False
    reserve_gib = prefs.get('reserve_gib')
    if not isinstance(reserve_gib, int) or isinstance(reserve_gib, bool) or not 1 <= reserve_gib <= 100:
        reserve_gib = fallback_reserve

    req_mount = bool(desk.config.get('require_mount', d.require_mount)) if (d.id == 'primary' and 'drives' not in desk.config) else d.require_mount
    disk_uuid = str(desk.config.get('ssd_uuid', d.uuid) or '').strip() if (d.id == 'primary' and 'drives' not in desk.config) else d.uuid
    srv_mod = sys.modules.get('server')
    ismount_fn = srv_mod.os.path.ismount if (srv_mod and hasattr(srv_mod, 'os')) else os.path.ismount

    status = {
        'id': d.id,
        'label': label,
        'mount': str(d.mount),
        'root': str(d.root),
        'uuid': disk_uuid,
        'fstype': d.fstype,
        'enabled': enabled,
        'is_default': d.id == default_id,
        'free': 0,
        'total': 0,
        'used': 0,
        'reserve_gib': reserve_gib,
        'ready': False,
        'writable': False,
        'full': False,
        'reason': '',
    }
    try:
        if req_mount:
            if not ismount_fn(d.mount):
                raise ValueError(f'{label} is not mounted.')
            if not disk_uuid:
                raise ValueError(f'{label} identity is not configured')
            device = Path('/dev/disk/by-uuid') / disk_uuid
            if not device.exists() or device.stat().st_rdev != d.mount.stat().st_dev:
                raise ValueError(f'The drive mounted at {d.mount} does not match {label}')
        if d.root.is_symlink():
            raise ValueError(f'{label} media folder must not be a symbolic link')
        if not d.root.exists():
            if not req_mount:
                raise ValueError(f'{label} media folder is missing')
            if d.mount.is_dir() and os.access(d.mount, os.W_OK):
                d.root.mkdir(exist_ok=True)
            else:
                raise ValueError(f'{label} media folder is missing')
        if not d.root.is_dir():
            raise ValueError(f'{label} media folder is missing')
        disk = shutil.disk_usage(d.root)
        d_total = disk.total if hasattr(disk, 'total') else disk[0]
        d_free = disk.free if hasattr(disk, 'free') else disk[2]
        status.update(free=d_free, total=d_total, used=max(0, d_total - d_free))
        if not os.access(d.root, os.W_OK):
            raise ValueError(f'{label} folder is not writable by the service user')
        status['ready'] = True
        need = reserve_gib * 1024**3 + max(0, int(min_free_bytes or 0))
        if d_free < reserve_gib * 1024**3 or (min_free_bytes > 0 and d_free < need):
            status['full'] = True
            status['reason'] = f'{label} free space is below the configured reserve'
        elif reserve and not enabled:
            status['reason'] = f'{label} is disabled in Settings'
        else:
            status['writable'] = enabled
    except OSError as exc:
        status['reason'] = str(exc)
    except ValueError as exc:
        status['reason'] = str(exc)
    if not status['ready'] and drive_count == 1:
        # Preserve traditional phrasing on single-drive installations.
        if 'is not mounted.' in status['reason']:
            status['reason'] = 'External Storage is not mounted. Downloads are waiting safely.'
    if reserve and status['ready'] and not status['writable'] and not status['reason']:
        status['reason'] = 'External Storage free space is below the configured reserve'
    return status


def all_status(desk, reserve=True, min_free_bytes=0):
    saved = desk.all_settings() if hasattr(desk, 'all_settings') else None
    if isinstance(saved, dict):
        drives = getattr(desk, 'drives_list', None) or normalize_drives(desk.config)
        ids = {d.id for d in drives}
        by_id = {d.id: d for d in drives}
        prefs_all = saved.get('drive_prefs', {})
        if not isinstance(prefs_all, dict):
            prefs_all = {}
        prio_raw = saved.get('drive_priority', [])
        prio = [str(x) for x in prio_raw] if isinstance(prio_raw, list) else []
        ordered = []
        seen = set()
        for did in prio:
            if did in by_id and did not in seen:
                ordered.append(by_id[did])
                seen.add(did)
        for d in drives:
            if d.id not in seen:
                ordered.append(d)
                seen.add(d.id)
        saved_def = str(saved.get('default_drive', '') or '').strip()
        if saved_def in ids and prefs_all.get(saved_def, {}).get('enabled', True) is not False:
            def_id = saved_def
        elif 'primary' in ids:
            def_id = 'primary'
        else:
            def_id = drives[0].id
        drive_failover = bool(saved.get('drive_failover', True))
        reserve_gib_default = int(saved.get('reserve_gib', 5))
    else:
        ordered = ordered_drives(desk)
        prefs_all = _drive_prefs(desk)
        def_id = default_drive_id(desk)
        drive_failover = failover_enabled(desk)
        reserve_gib_default = int(desk.get_setting('reserve_gib', 5))
    ctx = {'prefs': prefs_all, 'default_id': def_id, 'reserve_gib': reserve_gib_default, 'drive_count': len(ordered)}
    items = []
    for idx, d in enumerate(ordered, 1):
        st = drive_status(desk, d.id, reserve=reserve, min_free_bytes=min_free_bytes, _ctx=ctx)
        st['priority'] = idx
        items.append(st)
    ready_items = [x for x in items if x['ready']]
    writable_items = [x for x in items if x['writable']]
    agg_free = sum(x['free'] for x in ready_items)
    agg_total = sum(x['total'] for x in ready_items)
    agg_used = sum(x['used'] for x in ready_items)
    return {
        'drives': items,
        'default_drive': def_id,
        'drive_failover': drive_failover,
        'drive_priority': [x['id'] for x in items],
        'aggregate': {
            'free': agg_free,
            'total': agg_total,
            'used': agg_used,
            'count': len(items),
            'ready_count': len(ready_items),
            'writable_count': len(writable_items),
        },
    }


def select_write_drive(desk, preferred_id=None, estimated_bytes=0, allow_failover=None, _statuses=None):
    """Pick default/preferred writable drive, or fail over to next ready drive when full/offline."""
    from server import APIError
    use_failover = failover_enabled(desk) if allow_failover is None else bool(allow_failover)
    pref = str(preferred_id or '').strip()
    if pref in ('', 'auto'):
        pref = default_drive_id(desk)
    else:
        resolve_drive(desk, pref)  # Raises 404 for unknown drive ID

    ordered = ordered_drives(desk)
    candidates = [resolve_drive(desk, pref)]
    if use_failover:
        for d in ordered:
            if d.id != pref:
                candidates.append(d)

    reasons = []
    first_reason = ''
    for idx, spec in enumerate(candidates):
        st = _statuses.get(spec.id) if (_statuses is not None and not estimated_bytes) else None
        if st is None:
            st = drive_status(desk, spec.id, reserve=True, min_free_bytes=estimated_bytes)
        if st['writable']:
            return {
                'drive': spec,
                'status': st,
                'failover': idx > 0,
                'from_drive': pref if idx > 0 else '',
                'from_reason': first_reason if idx > 0 else '',
            }
        reason = st['reason'] or f"{st['label']} is unavailable"
        if idx == 0:
            first_reason = reason
        if len(candidates) > 1:
            reasons.append(f"{st['label']}: {reason}")
        else:
            reasons.append(reason)

    raise APIError(reasons[0] if len(reasons) == 1 else 'No writable drive available (' + '; '.join(reasons) + ')', 409)


def aggregate_storage_summary(desk, reserve=True, _all_status=None):
    """Unified storage summary dict compatible with legacy Desk.storage() callers."""
    summary = _all_status if _all_status is not None else all_status(desk, reserve=reserve)
    items = summary['drives']
    default_id = summary['default_drive']
    primary_st = next((x for x in items if x['id'] == default_id), items[0])

    if len(items) == 1:
        single = dict(primary_st)
        if reserve and single['ready'] and not single['writable']:
            single['ready'] = False
        single['drives'] = items
        single['default_drive'] = default_id
        single['active_drive'] = single['id']
        single['drive_failover'] = summary['drive_failover']
        single['failover_active'] = False
        single['failover_notice'] = ''
        single['aggregate'] = summary['aggregate']
        return single

    # Multiple drives configured
    if not reserve:
        any_ready = any(x['ready'] for x in items)
        return {
            'ready': any_ready,
            'root': primary_st['root'],
            'mount': primary_st['mount'],
            'free': summary['aggregate']['free'],
            'total': summary['aggregate']['total'],
            'reason': '' if any_ready else (primary_st['reason'] or 'No External Storage drives are mounted.'),
            'drives': items,
            'default_drive': default_id,
            'active_drive': primary_st['id'] if primary_st['ready'] else next((x['id'] for x in items if x['ready']), default_id),
            'drive_failover': summary['drive_failover'],
            'failover_active': False,
            'failover_notice': '',
            'aggregate': summary['aggregate'],
        }

    # reserve=True check: use default_drive or failover candidate
    try:
        picked = select_write_drive(desk, preferred_id=default_id, allow_failover=summary['drive_failover'], _statuses={x['id']: x for x in items})
        active = picked['status']
        failover_notice = ''
        if picked['failover']:
            failover_notice = f"{picked['from_reason']}; writing new jobs to {active['label']}."
        return {
            'ready': True,
            'root': active['root'],
            'mount': active['mount'],
            'free': summary['aggregate']['free'],
            'total': summary['aggregate']['total'],
            'reason': '',
            'drives': items,
            'default_drive': default_id,
            'active_drive': active['id'],
            'drive_failover': summary['drive_failover'],
            'failover_active': picked['failover'],
            'failover_notice': failover_notice,
            'aggregate': summary['aggregate'],
        }
    except Exception as exc:
        return {
            'ready': False,
            'root': primary_st['root'],
            'mount': primary_st['mount'],
            'free': summary['aggregate']['free'],
            'total': summary['aggregate']['total'],
            'reason': str(exc),
            'drives': items,
            'default_drive': default_id,
            'active_drive': default_id,
            'drive_failover': summary['drive_failover'],
            'failover_active': False,
            'failover_notice': '',
            'aggregate': summary['aggregate'],
        }


def save_drive_settings(desk, data):
    from server import APIError
    if not isinstance(data, dict):
        raise APIError('Invalid drive settings payload')
    drives = getattr(desk, 'drives_list', None) or normalize_drives(desk.config)
    valid_ids = {d.id for d in drives}

    if 'default_drive' in data:
        dd = str(data['default_drive'] or '').strip()
        if dd not in valid_ids:
            raise APIError('Selected default drive is not configured')
        prefs_check = _drive_prefs(desk).get(dd, {})
        next_prefs = data.get('drive_prefs', {}).get(dd, {}) if isinstance(data.get('drive_prefs'), dict) else {}
        if next_prefs.get('enabled', prefs_check.get('enabled', True)) is False:
            raise APIError('Default drive cannot be disabled')
        desk.set_setting('default_drive', dd)

    if 'drive_failover' in data:
        if type(data['drive_failover']) is not bool:
            raise APIError('drive_failover must be true or false')
        desk.set_setting('drive_failover', data['drive_failover'])

    if 'drive_priority' in data:
        raw_prio = data['drive_priority']
        if not isinstance(raw_prio, list) or any(str(x) not in valid_ids for x in raw_prio):
            raise APIError('Invalid drive priority list')
        deduped = list(dict.fromkeys(str(x) for x in raw_prio))
        for d in drives:
            if d.id not in deduped:
                deduped.append(d.id)
        desk.set_setting('drive_priority', deduped)

    if 'drive_prefs' in data:
        raw_prefs = data['drive_prefs']
        if not isinstance(raw_prefs, dict):
            raise APIError('Invalid drive preferences')
        current_prefs = dict(_drive_prefs(desk))
        cur_default = default_drive_id(desk)
        for did, cfg in raw_prefs.items():
            if did not in valid_ids or not isinstance(cfg, dict):
                raise APIError(f'Unknown drive preference target: {did}')
            entry = dict(current_prefs.get(did, {}))
            if 'label' in cfg:
                lbl = str(cfg['label'] or '').strip()[:64]
                if not lbl:
                    raise APIError('Drive label cannot be empty')
                entry['label'] = lbl
            if 'enabled' in cfg:
                if type(cfg['enabled']) is not bool:
                    raise APIError('Drive enabled flag must be true or false')
                if did == cur_default and cfg['enabled'] is False:
                    raise APIError('Switch the default drive before disabling this drive')
                entry['enabled'] = cfg['enabled']
            if 'reserve_gib' in cfg:
                rv = cfg['reserve_gib']
                if rv is None or rv == '':
                    entry.pop('reserve_gib', None)
                else:
                    if isinstance(rv, bool):
                        raise APIError('Reserve GiB must be an integer between 1 and 100')
                    rvi = int(rv)
                    if not 1 <= rvi <= 100:
                        raise APIError('Reserve GiB must be between 1 and 100')
                    entry['reserve_gib'] = rvi
            current_prefs[did] = entry
        desk.set_setting('drive_prefs', current_prefs)

    if 'reserve_gib' in data:
        rv = data['reserve_gib']
        if isinstance(rv, bool) or not 1 <= int(rv) <= 100:
            raise APIError('reserve_gib must be between 1 and 100')
        desk.set_setting('reserve_gib', int(rv))

    return all_status(desk)


def discover_block_devices(desk):
    """Best-effort read-only discovery of connected external partitions via lsblk."""
    configured = {d.uuid.lower(): d.id for d in (getattr(desk, 'drives_list', None) or []) if d.uuid}
    configured_mounts = {str(d.mount) for d in (getattr(desk, 'drives_list', None) or [])}
    try:
        out = subprocess.run(
            ['lsblk', '-J', '-p', '-b', '-o', 'NAME,SIZE,FSTYPE,LABEL,MOUNTPOINTS,UUID,MODEL'],
            capture_output=True, text=True, timeout=4, check=True,
        ).stdout
        devices = json.loads(out).get('blockdevices', [])
    except (OSError, ValueError, subprocess.SubprocessError):
        return []

    results = []
    def walk(nodes, parent_model=''):
        for node in nodes or []:
            model = str(node.get('model') or parent_model or '').strip()
            fstype = str(node.get('fstype') or '').strip().lower()
            uuid = str(node.get('uuid') or '').strip()
            mounts = [m for m in (node.get('mountpoints') or ([node['mountpoint']] if node.get('mountpoint') else [])) if m]
            sys_mount = any(m == '/' or m.startswith(('/boot', '/var', '/etc', '/usr', '/home')) for m in mounts)
            if uuid and fstype in ('exfat', 'ext4', 'ntfs', 'ntfs3') and not sys_mount:
                size_val = int(node.get('size') or 0)
                results.append({
                    'name': str(node.get('name') or ''),
                    'size': size_val,
                    'fstype': fstype,
                    'label': str(node.get('label') or '').strip(),
                    'uuid': uuid,
                    'model': model,
                    'mountpoints': mounts,
                    'configured_id': configured.get(uuid.lower(), ''),
                    'already_managed': uuid.lower() in configured or any(m in configured_mounts for m in mounts),
                })
            walk(node.get('children'), model)

    walk(devices)
    return results
