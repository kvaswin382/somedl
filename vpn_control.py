#!/usr/bin/env python3
"""Root-only VPN systemd helper: strict config apply, LAN access preservation, and teardown."""
import ipaddress
import json
import os
import pwd
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
import vpn

STATE = Path('/var/lib/zedair')
STATUS = Path('/var/lib/zedair-updates/vpn.json')
WG_DIR = Path('/etc/wireguard')
WG_IFACE = 'zedair-wg0'
WG_CONF = WG_DIR / f'{WG_IFACE}.conf'
OVPN_DIR = Path('/etc/openvpn/client')
OVPN_CONF = OVPN_DIR / 'zedair-ovpn.conf'
OVPN_AUTH = OVPN_DIR / 'zedair-ovpn.auth'
LAN_RULES_FILE = Path('/run/zedair-vpn-lan-rules.json')
LAN_TABLE = '51821'
LAN_RULE_PRIO = '90'


def _save_status(payload):
    parent = STATUS.parent
    parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    if parent.is_symlink() or parent.stat().st_uid != 0:
        raise ValueError('Unsafe VPN status directory')
    tmp = STATUS.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, indent=2) + '\n')
    tmp.chmod(0o644)
    os.replace(tmp, STATUS)


def _load_db_state():
    p = STATE / 'desk.sqlite3'
    if p.is_symlink() or p.stat().st_uid != pwd.getpwnam('zedair').pw_uid:
        raise ValueError('Unsafe ZDL database ownership')
    with sqlite3.connect('file:' + str(p) + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        settings = {r['key']: json.loads(r['value']) for r in db.execute('SELECT key, value FROM settings')}
        profiles = [dict(r) for r in db.execute('SELECT * FROM vpn_profiles')]
        return settings, profiles


def _run(cmd, check=True, timeout=20):
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, check=check, timeout=timeout)


def _bin(name, fallback):
    return shutil.which(name) or fallback


def detect_lan_context():
    """Inspect active host LAN routes & IPv4 addresses before activating a VPN tunnel."""
    ip_bin = _bin('ip', '/usr/sbin/ip')
    routes_res = _run([ip_bin, '-4', '-j', 'route', 'show'], check=False)
    addrs_res = _run([ip_bin, '-4', '-j', 'addr', 'show'], check=False)
    routes = json.loads(routes_res.stdout or '[]') if routes_res.returncode == 0 else []
    addrs = json.loads(addrs_res.stdout or '[]') if addrs_res.returncode == 0 else []

    default_route = next((r for r in routes if r.get('dst') == 'default' and r.get('gateway') and r.get('dev')), None)
    default_if = default_route['dev'] if default_route else ''
    default_gw = default_route['gateway'] if default_route else ''

    local_ips = []
    subnets = []
    for iface in addrs:
        name = iface.get('ifname', '')
        if not name or name in ('lo', WG_IFACE) or name.startswith('tun'):
            continue
        for info in iface.get('addr_info', []):
            if info.get('family') != 'inet':
                continue
            local = info.get('local')
            plen = info.get('prefixlen')
            if local and isinstance(plen, int):
                ip_obj = ipaddress.IPv4Address(local)
                if not ip_obj.is_loopback and not ip_obj.is_link_local:
                    local_ips.append({'ip': local, 'dev': name, 'prefix': plen})
                    net = ipaddress.IPv4Interface(f'{local}/{plen}').network
                    subnets.append({'cidr': str(net), 'ip': str(net.network_address), 'mask': str(net.netmask), 'dev': name})

    return {'default_gw': default_gw, 'default_if': default_if, 'local_ips': local_ips, 'subnets': subnets}


def apply_lan_preservation(ctx):
    """Route inbound LAN replies (Web UI, SSH, mDNS) directly out the LAN interface via table 51821."""
    if not ctx or not ctx.get('default_gw') or not ctx.get('default_if'):
        return False
    ip_bin = _bin('ip', '/usr/sbin/ip')
    _run([ip_bin, 'route', 'replace', 'default', 'via', ctx['default_gw'], 'dev', ctx['default_if'], 'table', LAN_TABLE], check=False)
    for sub in ctx.get('subnets', []):
        _run([ip_bin, 'route', 'replace', sub['cidr'], 'dev', sub['dev'], 'scope', 'link', 'table', LAN_TABLE], check=False)

    added_ips = []
    for item in ctx.get('local_ips', []):
        ip = item['ip']
        _run([ip_bin, 'rule', 'del', 'from', f'{ip}/32', 'table', LAN_TABLE, 'priority', LAN_RULE_PRIO], check=False)
        res = _run([ip_bin, 'rule', 'add', 'from', f'{ip}/32', 'table', LAN_TABLE, 'priority', LAN_RULE_PRIO], check=False)
        if res.returncode == 0:
            added_ips.append(ip)

    if added_ips:
        LAN_RULES_FILE.write_text(json.dumps({'ips': added_ips}))
        LAN_RULES_FILE.chmod(0o600)
        return True
    return False


def clear_lan_preservation():
    ip_bin = _bin('ip', '/usr/sbin/ip')
    if LAN_RULES_FILE.is_file():
        try:
            data = json.loads(LAN_RULES_FILE.read_text())
            for ip in data.get('ips', []):
                _run([ip_bin, 'rule', 'del', 'from', f'{ip}/32', 'table', LAN_TABLE, 'priority', LAN_RULE_PRIO], check=False)
        except (OSError, ValueError):
            pass
        LAN_RULES_FILE.unlink(missing_ok=True)
    _run([ip_bin, 'route', 'flush', 'table', LAN_TABLE], check=False)


def stop_tunnels():
    if WG_CONF.is_file() or Path(f'/sys/class/net/{WG_IFACE}').exists():
        _run([_bin('wg-quick', '/usr/bin/wg-quick'), 'down', str(WG_CONF if WG_CONF.is_file() else WG_IFACE)], check=False)
    _run([_bin('systemctl', '/usr/bin/systemctl'), 'stop', 'zedair-openvpn.service'], check=False)
    if shutil.which('resolvectl'):
        _run(['resolvectl', 'revert', WG_IFACE], check=False)
        _run(['resolvectl', 'revert', 'tun0'], check=False)
    clear_lan_preservation()
    for p in (WG_CONF, OVPN_CONF, OVPN_AUTH):
        p.unlink(missing_ok=True)


def _iface_ips(iface):
    res = _run([_bin('ip', '/usr/sbin/ip'), '-j', 'addr', 'show', 'dev', iface], check=False)
    if res.returncode != 0:
        return []
    out = []
    for item in json.loads(res.stdout or '[]'):
        for info in item.get('addr_info', []):
            if info.get('local') and not str(info['local']).startswith('fe80:'):
                out.append(f"{info['local']}/{info.get('prefixlen', '')}")
    return out


def _wg_handshake(iface):
    res = _run([_bin('wg', '/usr/bin/wg'), 'show', iface, 'dump'], check=False)
    if res.returncode != 0:
        return None
    for line in res.stdout.splitlines()[1:]:
        cols = line.split('\t')
        if len(cols) >= 5 and cols[4].isdigit():
            val = int(cols[4])
            if val > 0:
                return val
    return None


def _open_wg(profile, conf_text, lan_ctx):
    parsed = vpn.parse_wireguard(conf_text)
    dns_ips = parsed.get('dns', []) if profile.get('use_vpn_dns', 1) else []
    has_resolvconf = bool(shutil.which('resolvconf'))
    if not profile.get('use_vpn_dns', 1) or (dns_ips and not has_resolvconf):
        lines = [ln for ln in conf_text.splitlines() if not ln.lower().startswith('dns =')]
        conf_text = '\n'.join(lines) + '\n'
    WG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    WG_CONF.write_text(conf_text)
    WG_CONF.chmod(0o600)
    up = _run([_bin('wg-quick', '/usr/bin/wg-quick'), 'up', str(WG_CONF)], check=False, timeout=25)
    if up.returncode != 0:
        msg = (up.stderr or up.stdout or 'wg-quick failed').strip()
        raise ValueError(msg)
    if dns_ips and not has_resolvconf and shutil.which('resolvectl'):
        _run(['resolvectl', 'dns', WG_IFACE, *dns_ips], check=False)
        _run(['resolvectl', 'domain', WG_IFACE, '~.'], check=False)
    lan_ok = apply_lan_preservation(lan_ctx) if profile.get('preserve_lan', 1) else False
    ips = _iface_ips(WG_IFACE)
    if not ips:
        raise ValueError(f'WireGuard interface {WG_IFACE} did not obtain an address')
    return {
        'state': 'connected',
        'enabled': True,
        'protocol': 'wireguard',
        'profile_id': profile['id'],
        'profile_name': profile['name'],
        'interface': WG_IFACE,
        'virtual_ips': ips,
        'endpoint': parsed.get('endpoint', profile.get('endpoint', '')),
        'dns': dns_ips,
        'lan_preserved': lan_ok or bool(profile.get('preserve_lan', 1)),
        'connected_at': time.time(),
        'handshake_at': _wg_handshake(WG_IFACE),
        'error': '',
        'log': (up.stdout or '')[-1500:],
    }


def _open_openvpn(profile, conf_text, auth_src, lan_ctx):
    OVPN_DIR.mkdir(mode=0o755, parents=True, exist_ok=True)
    extra = []
    if profile.get('preserve_lan', 1) and lan_ctx.get('default_gw'):
        for sub in lan_ctx.get('subnets', []):
            extra.append(f"route {sub['ip']} {sub['mask']} net_gateway")
    if auth_src and auth_src.is_file() and not auth_src.is_symlink():
        OVPN_AUTH.write_text(auth_src.read_text())
        OVPN_AUTH.chmod(0o600)
        extra.append(f'auth-user-pass {OVPN_AUTH}')
    if profile.get('use_vpn_dns', 1):
        resolver_up = Path('/etc/openvpn/update-systemd-resolved')
        if resolver_up.is_file():
            extra.extend(['script-security 2', f'up {resolver_up}', f'down {resolver_up}', 'down-pre'])

    OVPN_CONF.write_text(conf_text.rstrip() + '\n' + '\n'.join(extra) + '\n')
    OVPN_CONF.chmod(0o600)
    _run(['/usr/bin/systemctl', 'start', 'zedair-openvpn.service'], check=True, timeout=20)
    lan_ok = apply_lan_preservation(lan_ctx) if profile.get('preserve_lan', 1) else False

    deadline = time.monotonic() + 18
    ips = []
    while time.monotonic() < deadline:
        st = _run(['/usr/bin/systemctl', 'is-active', 'zedair-openvpn.service'], check=False)
        if st.returncode != 0:
            break
        ips = _iface_ips('tun0')
        if ips:
            break
        time.sleep(0.5)

    journal = _run(['/usr/bin/journalctl', '-u', 'zedair-openvpn.service', '-n', '25', '--no-pager', '-o', 'cat'], check=False)
    log_tail = (journal.stdout or '')[-2500:]
    if not ips:
        raise ValueError('OpenVPN tunnel failed to connect within 18s. Inspect VPN diagnostics log.')
    return {
        'state': 'connected',
        'enabled': True,
        'protocol': 'openvpn',
        'profile_id': profile['id'],
        'profile_name': profile['name'],
        'interface': 'tun0',
        'virtual_ips': ips,
        'endpoint': profile.get('endpoint', ''),
        'dns': [],
        'lan_preserved': lan_ok or bool(profile.get('preserve_lan', 1)),
        'connected_at': time.time(),
        'handshake_at': None,
        'error': '',
        'log': log_tail,
    }


def execute(boot=False):
    if os.geteuid() != 0:
        raise ValueError('Root privileges required')
    settings, profiles = _load_db_state()
    desired = settings.get('vpn_desired') or {}
    active_id = str(desired.get('profile_id') or settings.get('vpn_active_profile') or '')
    profile = next((p for p in profiles if p['id'] == active_id), None)

    if boot:
        want = bool(desired.get('enabled')) or bool(profile and profile.get('auto_connect'))
    else:
        want = bool(desired.get('enabled'))

    stop_tunnels()
    if not want:
        _save_status({
            'state': 'disconnected',
            'enabled': False,
            'protocol': profile['protocol'] if profile else '',
            'profile_id': profile['id'] if profile else '',
            'profile_name': profile['name'] if profile else '',
            'interface': '',
            'virtual_ips': [],
            'endpoint': '',
            'dns': [],
            'error': '',
            'log': 'VPN disconnected cleanly.',
            'updated_at': time.time(),
        })
        return 'VPN disconnected'

    if not profile:
        raise ValueError('Selected VPN profile not found')

    uid = pwd.getpwnam('zedair').pw_uid
    conf_src = STATE / 'vpn' / 'profiles' / f"{profile['id']}.conf"
    auth_src = STATE / 'vpn' / 'profiles' / f"{profile['id']}.auth"
    if not conf_src.is_file() or conf_src.is_symlink() or conf_src.stat().st_uid != uid:
        raise ValueError('Unsafe or missing VPN profile configuration')

    raw_conf = conf_src.read_text()
    if profile['protocol'] == 'wireguard':
        validated = vpn.parse_wireguard(raw_conf)
    else:
        validated = vpn.parse_openvpn(raw_conf)

    lan_ctx = detect_lan_context()
    try:
        if profile['protocol'] == 'wireguard':
            result = _open_wg(profile, validated['canonical'], lan_ctx)
        else:
            result = _open_openvpn(profile, validated['canonical'], auth_src, lan_ctx)
        result['updated_at'] = time.time()
        _save_status(result)
        return f"VPN connected ({profile['protocol']}: {profile['name']})"
    except Exception as exc:
        stop_tunnels()
        msg = vpn.redact_vpn_text(str(exc))[:500]
        _save_status({
            'state': 'error',
            'enabled': False,
            'protocol': profile['protocol'],
            'profile_id': profile['id'],
            'profile_name': profile['name'],
            'interface': '',
            'virtual_ips': [],
            'endpoint': profile.get('endpoint', ''),
            'dns': [],
            'error': msg,
            'log': msg,
            'updated_at': time.time(),
        })
        raise


def install():
    if os.geteuid() != 0:
        raise ValueError('Root required')
    Path('/etc/systemd/system/zedair-vpn.service').write_text(
        '[Unit]\nDescription=ZDL VPN Control\nAfter=network-online.target\n'
        '[Service]\nType=oneshot\n'
        'ExecStart=/opt/zedair/venv/bin/python /opt/zedair/vpn_control.py\n'
        'TimeoutStartSec=45\nUMask=0077\n'
    )
    Path('/etc/systemd/system/zedair-vpn.service').chmod(0o644)

    Path('/etc/systemd/system/zedair-vpn-boot.service').write_text(
        '[Unit]\nDescription=ZDL VPN Auto-Connect on Boot\n'
        'After=network-online.target\nWants=network-online.target\n'
        '[Service]\nType=oneshot\n'
        'ExecStart=/opt/zedair/venv/bin/python /opt/zedair/vpn_control.py --boot\n'
        'TimeoutStartSec=45\nUMask=0077\n'
        '[Install]\nWantedBy=multi-user.target\n'
    )
    Path('/etc/systemd/system/zedair-vpn-boot.service').chmod(0o644)

    ovpn_bin = _bin('openvpn', '/usr/sbin/openvpn')
    Path('/etc/systemd/system/zedair-openvpn.service').write_text(
        '[Unit]\nDescription=ZDL OpenVPN Tunnel\nAfter=network-online.target\n'
        '[Service]\nType=simple\n'
        f'ExecStart={ovpn_bin} --config {OVPN_CONF}\n'
        'Restart=on-failure\nRestartSec=5\nUMask=0077\n'
    )
    Path('/etc/systemd/system/zedair-openvpn.service').chmod(0o644)

    subprocess.run(['/usr/bin/systemctl', 'daemon-reload'], check=True)
    subprocess.run(['/usr/bin/systemctl', 'enable', 'zedair-vpn-boot.service'], check=False)


if __name__ == '__main__':
    try:
        detail = execute(boot='--boot' in sys.argv[1:])
        print(detail, flush=True)
    except Exception as exc:
        print(vpn.redact_vpn_text(str(exc)), file=sys.stderr, flush=True)
        raise SystemExit(1)
