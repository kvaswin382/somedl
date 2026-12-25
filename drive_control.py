#!/usr/bin/env python3
"""Root-only multi-drive mount manager for ZDL (/etc/fstab + /etc/zedair/config.json).

Never formats or partitions a drive. Existing files stay untouched inside <mount>/Zedair.
"""
import argparse
import datetime
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
from pathlib import Path

CONFIG = Path('/etc/zedair/config.json')
DRIVES_BASE = Path('/srv/zedair-drives')
UUID_RE = re.compile(r'^[A-Fa-f0-9-]+$')
ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,31}$')


def run(*args, capture=False):
    return subprocess.run(
        [str(a) for a in args],
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def save(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.zedair-new')
    temp.write_text(content)
    temp.chmod(mode)
    os.replace(temp, path)


def slugify(raw, fallback='drive'):
    s = re.sub(r'[^a-z0-9]+', '-', str(raw or '').lower()).strip('-')
    s = s[:32].strip('-')
    return s if s and ID_RE.fullmatch(s) else fallback


def normalize_config_drives(config):
    raw = config.get('drives')
    if isinstance(raw, list) and raw:
        return [dict(item) for item in raw if isinstance(item, dict)]
    return [{
        'id': 'primary',
        'label': 'Primary Drive',
        'mount': config['mount'],
        'uuid': config.get('ssd_uuid', ''),
        'fstype': config.get('fstype', 'exfat'),
        'require_mount': config.get('require_mount', True),
    }]


def fstab_entry(uuid, mount, fstype, uid, gid):
    if fstype in ('exfat', 'ntfs', 'ntfs3'):
        return f'UUID={uuid} {mount} {fstype} defaults,nofail,x-systemd.device-timeout=10,uid={uid},gid={gid},fmask=0177,dmask=0077,noexec,nodev,nosuid 0 0'
    if fstype == 'ext4':
        return f'UUID={uuid} {mount} ext4 defaults,nofail,x-systemd.device-timeout=10,noexec,nodev,nosuid 0 0'
    raise ValueError(f'Unsupported drive filesystem: {fstype}. Use exfat or ext4.')


def add_drive(uuid, label='', drive_id='', fstype='exfat', restart=True):
    if os.geteuid() != 0:
        raise SystemExit('Run as root: sudo /opt/zedair/manage-drives.sh ...')
    if not CONFIG.is_file():
        raise SystemExit('ZDL config not found. Run install.sh first.')
    if not UUID_RE.fullmatch(uuid):
        raise SystemExit('Invalid disk UUID')

    config = json.loads(CONFIG.read_text())
    drives = normalize_config_drives(config)
    existing_ids = {d['id'] for d in drives}
    existing_uuids = {str(d.get('uuid', '')).lower() for d in drives if d.get('uuid')}

    if uuid.lower() in existing_uuids:
        raise SystemExit(f'Drive UUID {uuid} is already configured in ZDL.')

    idx = len(drives) + 1
    chosen_id = drive_id.strip().lower() if drive_id else slugify(label or f'drive-{idx}', fallback=f'drive-{idx}')
    while chosen_id in existing_ids:
        chosen_id = f'drive-{idx}'
        idx += 1
    if not ID_RE.fullmatch(chosen_id):
        raise SystemExit('Drive id must use lowercase letters, digits, or hyphens (1-32 chars).')

    mount = DRIVES_BASE / chosen_id
    if mount.exists() and any(mount.iterdir()):
        raise SystemExit(f'{mount} already exists and is not empty.')

    dev = Path('/dev/disk/by-uuid') / uuid
    if not dev.exists():
        raise SystemExit(f'Drive UUID {uuid} is not currently connected.')

    fstab = Path('/etc/fstab').read_text()
    for line in fstab.splitlines():
        fields = line.split()
        if fields and not fields[0].startswith('#') and (uuid.lower() in fields[0].lower() or (len(fields) > 1 and fields[1] == str(mount))):
            raise SystemExit(f'An /etc/fstab entry already references {uuid} or {mount}.')

    user = pwd.getpwnam('zedair')
    DRIVES_BASE.mkdir(parents=True, exist_ok=True, mode=0o755)
    mount.mkdir(parents=True, exist_ok=True, mode=0o555)
    mount.chmod(0o555)

    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    shutil.copy2('/etc/fstab', f'/etc/fstab.zedair-backup-{stamp}')
    entry = fstab_entry(uuid, mount, fstype.lower(), user.pw_uid, user.pw_gid)
    save(Path('/etc/fstab'), fstab.rstrip() + f'\n\n# ZDL Additional Storage ({chosen_id}) — never format\n' + entry + '\n')

    run('systemctl', 'daemon-reload')
    run('mount', mount)
    actual = os.stat(dev).st_rdev
    if not os.path.ismount(mount) or os.stat(mount).st_dev != actual:
        raise SystemExit(f'Mount verification failed for {mount}')

    media_root = mount / 'Zedair'
    if media_root.is_symlink():
        raise SystemExit('Media folder must be a real directory, not a symlink.')
    media_root.mkdir(exist_ok=True)
    if fstype.lower() == 'ext4':
        os.chown(media_root, user.pw_uid, user.pw_gid)
        media_root.chmod(0o700)
    for folder in ('YouTube', 'Instagram', 'X', 'Threads', 'Torrents'):
        sub = media_root / folder
        sub.mkdir(exist_ok=True)
        if fstype.lower() == 'ext4':
            os.chown(sub, user.pw_uid, user.pw_gid)

    drives.append({
        'id': chosen_id,
        'label': (label or f'Drive {len(drives) + 1}').strip()[:64],
        'mount': str(mount),
        'uuid': uuid,
        'fstype': fstype.lower(),
        'require_mount': True,
    })
    config['drives'] = drives
    save(CONFIG, json.dumps(config, indent=2) + '\n', 0o640)
    os.chown(CONFIG, 0, user.pw_gid)

    if restart:
        for svc in ('zedair-transmission.service', 'zedair.service'):
            if Path('/etc/systemd/system/' + svc).exists():
                subprocess.run(['systemctl', 'restart', svc], check=False)

    print(f'Mounted and registered ZDL drive "{chosen_id}" at {mount}')


def remove_drive(drive_id, unmount=True, restart=True):
    if os.geteuid() != 0:
        raise SystemExit('Run as root: sudo /opt/zedair/manage-drives.sh ...')
    if drive_id == 'primary':
        raise SystemExit('Primary drive cannot be removed here; manage secondary drives only.')
    config = json.loads(CONFIG.read_text())
    drives = normalize_config_drives(config)
    target = next((d for d in drives if d['id'] == drive_id), None)
    if not target:
        raise SystemExit(f'Drive "{drive_id}" is not registered.')

    mount = Path(target['mount'])
    uuid = str(target.get('uuid', ''))
    if unmount and os.path.ismount(mount):
        run('umount', mount)

    fstab = Path('/etc/fstab').read_text()
    kept = []
    for line in fstab.splitlines():
        fields = line.split()
        if fields and not fields[0].startswith('#'):
            if (uuid and uuid.lower() in fields[0].lower()) or (len(fields) > 1 and fields[1] == str(mount)):
                continue
        kept.append(line)
    save(Path('/etc/fstab'), '\n'.join(kept).rstrip() + '\n')

    config['drives'] = [d for d in drives if d['id'] != drive_id]
    user = pwd.getpwnam('zedair')
    save(CONFIG, json.dumps(config, indent=2) + '\n', 0o640)
    os.chown(CONFIG, 0, user.pw_gid)
    run('systemctl', 'daemon-reload')
    if restart:
        for svc in ('zedair-transmission.service', 'zedair.service'):
            if Path('/etc/systemd/system/' + svc).exists():
                subprocess.run(['systemctl', 'restart', svc], check=False)
    print(f'Removed drive "{drive_id}" from ZDL configuration (files on disk remain untouched).')


def list_drives():
    config = json.loads(CONFIG.read_text()) if CONFIG.is_file() else {'mount': '/srv/zedair-ssd'}
    for d in normalize_config_drives(config):
        m = Path(d['mount'])
        print(f"- {d['id']} | {d.get('label', d['id'])} | mount={m} | mounted={os.path.ismount(m)} | uuid={d.get('uuid', '')}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list')
    p_add = sub.add_parser('add')
    p_add.add_argument('--uuid', required=True)
    p_add.add_argument('--label', default='')
    p_add.add_argument('--id', default='')
    p_add.add_argument('--fstype', default='exfat')
    p_add.add_argument('--no-restart', action='store_true')
    p_rm = sub.add_parser('remove')
    p_rm.add_argument('--id', required=True)
    p_rm.add_argument('--keep-mounted', action='store_true')
    p_rm.add_argument('--no-restart', action='store_true')

    args = parser.parse_args()
    if args.cmd == 'list':
        list_drives()
    elif args.cmd == 'add':
        add_drive(args.uuid, label=args.label, drive_id=args.id, fstype=args.fstype, restart=not args.no_restart)
    elif args.cmd == 'remove':
        remove_drive(args.id, unmount=not args.keep_mounted, restart=not args.no_restart)


if __name__ == '__main__':
    main()
