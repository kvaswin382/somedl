"""WireGuard and OpenVPN profile management, strict sanitization, geo lookup, and telemetry."""
import base64
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from notifications import sanitized

PROFILE_ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,31}$')
HOST_RE = re.compile(r'^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$')

WG_BLOCKED_KEYS = {'preup', 'postup', 'predown', 'postdown', 'saveconfig', 'table'}
WG_ALLOWED_INTERFACE = {'privatekey', 'address', 'dns', 'mtu', 'listenport'}
WG_ALLOWED_PEER = {'publickey', 'presharedkey', 'endpoint', 'allowedips', 'persistentkeepalive'}

OVPN_BLOCKED_DIRECTIVES = {
    'script-security', 'up', 'down', 'route-up', 'route-pre-down', 'ipchange',
    'learn-address', 'client-connect', 'client-disconnect', 'tls-verify',
    'auth-user-pass-verify', 'plugin', 'setenv', 'setenv-safe', 'chroot', 'cd',
    'management', 'log', 'log-append', 'writepid', 'status', 'tmp-dir',
    'askpass', 'daemon', 'syslog', 'user', 'group', 'dev-node',
    'ifconfig-pool-persist', 'client-config-dir', 'external-files',
    'ca', 'cert', 'key', 'tls-auth', 'tls-crypt', 'tls-crypt-v2', 'dh', 'pkcs12',
    'up-restart', 'down-pre', 'up-delay', 'route-delay',
}
OVPN_INLINE_BLOCKS = {'ca', 'cert', 'key', 'tls-auth', 'tls-crypt', 'tls-crypt-v2', 'extra-certs', 'crl-verify', 'dh'}
OVPN_STRIP_DIRECTIVES = {'auth-user-pass', 'block-outside-dns', 'redirect-private'}

STATUS_FILE_DEFAULT = Path('/var/lib/zedair-updates/vpn.json')
_GEO_CACHE = {}
_RATE_CACHE = {}


def ensure_schema(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS vpn_profiles (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            protocol TEXT NOT NULL,
            endpoint TEXT NOT NULL DEFAULT '',
            has_auth INTEGER NOT NULL DEFAULT 0,
            preserve_lan INTEGER NOT NULL DEFAULT 1,
            use_vpn_dns INTEGER NOT NULL DEFAULT 1,
            auto_connect INTEGER NOT NULL DEFAULT 0,
            created REAL NOT NULL,
            updated REAL NOT NULL
        )
    ''')
    db.commit()


def _valid_wg_key(raw):
    text = str(raw or '').strip()
    if len(text) != 44:
        return False
    try:
        return len(base64.b64decode(text.encode('ascii'), validate=True)) == 32
    except Exception:
        return False


def _parse_endpoint(raw):
    text = str(raw or '').strip()
    if not text or any(c.isspace() for c in text):
        raise ValueError('Endpoint cannot contain whitespace')
    host = ''
    port_str = ''
    if text.startswith('['):
        end = text.find(']')
        if end <= 1 or end + 2 > len(text) or text[end + 1] != ':':
            raise ValueError(f'Invalid IPv6 Endpoint: {text}')
        host = text[1:end]
        port_str = text[end + 2:]
        ipaddress.IPv6Address(host)
        canonical_host = f'[{host}]'
    else:
        if ':' not in text:
            raise ValueError(f'Endpoint must be host:port: {text}')
        host, port_str = text.rsplit(':', 1)
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            if not HOST_RE.fullmatch(host):
                raise ValueError(f'Invalid Endpoint host: {host}')
        canonical_host = host
    if not port_str.isdigit() or not 1 <= int(port_str) <= 65535:
        raise ValueError(f'Invalid Endpoint port: {port_str}')
    return f'{canonical_host}:{int(port_str)}'


def _slug_id(name):
    slug = re.sub(r'[^a-z0-9]+', '-', str(name or '').lower()).strip('-')[:24]
    base = slug or 'vpn'
    return f'{base}-{secrets.token_hex(3)}'


def parse_wireguard(raw_text):
    """Validate and canonicalize WireGuard INI config; reject arbitrary command directives."""
    if not isinstance(raw_text, str):
        raise ValueError('WireGuard config must be text')
    if '\x00' in raw_text or len(raw_text) > 65536:
        raise ValueError('Invalid or oversized WireGuard config')

    section = ''
    iface = {}
    peers = []
    cur_peer = None

    for line_no, raw_line in enumerate(raw_text.replace('\r\n', '\n').split('\n'), 1):
        line = raw_line.strip()
        if not line or line.startswith('#') or line.startswith(';'):
            continue
        if any(ord(c) < 32 and c != '\t' for c in line):
            raise ValueError(f'Invalid control character on line {line_no}')
        if line.startswith('[') and line.endswith(']'):
            sec_name = line[1:-1].strip().lower()
            if sec_name not in ('interface', 'peer'):
                raise ValueError(f'Unsupported WireGuard section on line {line_no}: {sec_name}')
            if sec_name == 'interface':
                if iface:
                    raise ValueError('Multiple [Interface] sections are not supported')
                section = 'interface'
            else:
                cur_peer = {}
                peers.append(cur_peer)
                section = 'peer'
            continue
        if '=' not in line:
            raise ValueError(f'Malformed WireGuard line {line_no}')
        k, v = line.split('=', 1)
        key = k.strip().lower()
        val = v.strip()
        if key in WG_BLOCKED_KEYS:
            raise ValueError(f'Disallowed WireGuard directive "{k.strip()}" (command hooks are disabled for security)')
        if section == 'interface':
            if key not in WG_ALLOWED_INTERFACE:
                raise ValueError(f'Unsupported WireGuard [Interface] option: {k.strip()}')
            iface[key] = val
        elif section == 'peer':
            if key not in WG_ALLOWED_PEER:
                raise ValueError(f'Unsupported WireGuard [Peer] option: {k.strip()}')
            cur_peer[key] = val
        else:
            raise ValueError(f'Option outside [Interface]/[Peer] on line {line_no}')

    if not iface or not peers:
        raise ValueError('WireGuard config requires both [Interface] and [Peer] sections')
    if not _valid_wg_key(iface.get('privatekey', '')):
        raise ValueError('WireGuard [Interface] PrivateKey is missing or invalid base64')
    if not iface.get('address'):
        raise ValueError('WireGuard [Interface] Address is required')

    addrs = []
    for item in iface['address'].split(','):
        part = item.strip()
        if not part:
            continue
        addrs.append(str(ipaddress.ip_interface(part)))
    if not addrs:
        raise ValueError('WireGuard [Interface] Address cannot be empty')

    dns_ips = []
    if iface.get('dns'):
        for item in iface['dns'].split(','):
            part = item.strip()
            if part:
                dns_ips.append(str(ipaddress.ip_address(part)))

    mtu = None
    if iface.get('mtu'):
        if not iface['mtu'].isdigit() or not 576 <= int(iface['mtu']) <= 9000:
            raise ValueError('WireGuard MTU must be between 576 and 9000')
        mtu = int(iface['mtu'])

    listen_port = None
    if iface.get('listenport'):
        if not iface['listenport'].isdigit() or not 1 <= int(iface['listenport']) <= 65535:
            raise ValueError('WireGuard ListenPort must be 1–65535')
        listen_port = int(iface['listenport'])

    clean_peers = []
    endpoints = []
    for idx, p in enumerate(peers, 1):
        if not _valid_wg_key(p.get('publickey', '')):
            raise ValueError(f'WireGuard Peer #{idx} PublicKey is missing or invalid')
        psk = ''
        if p.get('presharedkey'):
            if not _valid_wg_key(p['presharedkey']):
                raise ValueError(f'WireGuard Peer #{idx} PresharedKey is invalid')
            psk = p['presharedkey'].strip()
        ep = ''
        if p.get('endpoint'):
            ep = _parse_endpoint(p['endpoint'])
            endpoints.append(ep)
        raw_allowed = p.get('allowedips', '0.0.0.0/0, ::/0')
        allowed = []
        for net in raw_allowed.split(','):
            n = net.strip()
            if n:
                allowed.append(str(ipaddress.ip_network(n, strict=False)))
        if not allowed:
            allowed = ['0.0.0.0/0', '::/0']
        keepalive = None
        if p.get('persistentkeepalive') and p['persistentkeepalive'].lower() != 'off':
            if not p['persistentkeepalive'].isdigit() or not 0 <= int(p['persistentkeepalive']) <= 3600:
                raise ValueError('WireGuard PersistentKeepalive must be 0–3600')
            keepalive = int(p['persistentkeepalive'])
        clean_peers.append({
            'publickey': p['publickey'].strip(),
            'presharedkey': psk,
            'endpoint': ep,
            'allowedips': ', '.join(allowed),
            'keepalive': keepalive,
        })

    out = ['[Interface]', f'PrivateKey = {iface["privatekey"].strip()}', f'Address = {", ".join(addrs)}']
    if dns_ips:
        out.append(f'DNS = {", ".join(dns_ips)}')
    if mtu is not None:
        out.append(f'MTU = {mtu}')
    if listen_port is not None:
        out.append(f'ListenPort = {listen_port}')
    for peer in clean_peers:
        out.append('')
        out.append('[Peer]')
        out.append(f'PublicKey = {peer["publickey"]}')
        if peer['presharedkey']:
            out.append(f'PresharedKey = {peer["presharedkey"]}')
        if peer['endpoint']:
            out.append(f'Endpoint = {peer["endpoint"]}')
        out.append(f'AllowedIPs = {peer["allowedips"]}')
        if peer['keepalive'] is not None:
            out.append(f'PersistentKeepalive = {peer["keepalive"]}')

    return {
        'canonical': '\n'.join(out) + '\n',
        'endpoint': endpoints[0] if endpoints else '',
        'addresses': addrs,
        'dns': dns_ips,
    }


def build_wireguard(fields):
    """Build and strictly validate WireGuard config from structured form inputs."""
    priv = str(fields.get('private_key') or '').strip()
    addr = str(fields.get('address') or '').strip()
    dns = str(fields.get('dns') or '').strip()
    pub = str(fields.get('public_key') or '').strip()
    psk = str(fields.get('preshared_key') or '').strip()
    ep = str(fields.get('endpoint') or '').strip()
    allowed = str(fields.get('allowed_ips') or '0.0.0.0/0, ::/0').strip()
    keepalive = str(fields.get('keepalive') or '25').strip()
    lines = ['[Interface]', f'PrivateKey = {priv}', f'Address = {addr}']
    if dns:
        lines.append(f'DNS = {dns}')
    lines.extend(['', '[Peer]', f'PublicKey = {pub}'])
    if psk:
        lines.append(f'PresharedKey = {psk}')
    if ep:
        lines.append(f'Endpoint = {ep}')
    lines.append(f'AllowedIPs = {allowed}')
    if keepalive:
        lines.append(f'PersistentKeepalive = {keepalive}')
    return parse_wireguard('\n'.join(lines))


def parse_openvpn(raw_text):
    """Validate and sanitize OpenVPN .ovpn text; block script execution and external file paths."""
    if not isinstance(raw_text, str):
        raise ValueError('OpenVPN config must be text')
    if '\x00' in raw_text or len(raw_text) > 262144:
        raise ValueError('Invalid or oversized OpenVPN config')

    lines = raw_text.replace('\r\n', '\n').split('\n')
    clean = []
    remotes = []
    has_client = False
    has_ca = False
    has_auth_directive = False
    in_block = None

    for line_no, raw_line in enumerate(lines, 1):
        stripped = raw_line.strip()
        if any(ord(c) < 32 and c != '\t' for c in raw_line):
            raise ValueError(f'Invalid control character on line {line_no}')

        if in_block:
            if stripped == f'</{in_block}>':
                clean.append(stripped)
                in_block = None
            else:
                clean.append(raw_line.rstrip())
            continue

        if not stripped or stripped.startswith('#') or stripped.startswith(';'):
            continue

        if stripped.startswith('<') and stripped.endswith('>') and not stripped.startswith('</'):
            tag = stripped[1:-1].strip().lower()
            if tag not in OVPN_INLINE_BLOCKS:
                raise ValueError(f'Unsupported inline block <{tag}> on line {line_no}')
            in_block = tag
            if tag == 'ca':
                has_ca = True
            clean.append(f'<{tag}>')
            continue

        parts = stripped.split()
        cmd = parts[0].lower()
        if cmd == 'setenv' and parts[1:] == ['CLIENT_CERT', '0']:
            clean.append('setenv CLIENT_CERT 0')
            continue
        if cmd in OVPN_BLOCKED_DIRECTIVES:
            raise ValueError(f'Disallowed OpenVPN directive "{parts[0]}" on line {line_no} (script hooks and external file paths are blocked)')
        if cmd == 'setenv' or (cmd.startswith('setenv') and cmd != 'setenv-safe'):
            raise ValueError(f'Disallowed OpenVPN directive "{parts[0]}" on line {line_no}')
        if cmd == 'dev':
            dev_val = parts[1].lower() if len(parts) > 1 else ''
            if not dev_val.startswith('tun'):
                raise ValueError('Only TUN OpenVPN interfaces (dev tun) are supported')
            continue
        if cmd in OVPN_STRIP_DIRECTIVES:
            if cmd == 'auth-user-pass':
                has_auth_directive = True
            continue
        if cmd == 'client':
            has_client = True
        elif cmd == 'remote' and len(parts) >= 2:
            host = parts[1].strip()
            if not (HOST_RE.fullmatch(host) or _is_ip(host)):
                raise ValueError(f'Invalid OpenVPN remote host: {host}')
            port = 1194
            if len(parts) >= 3:
                if not parts[2].isdigit() or not 1 <= int(parts[2]) <= 65535:
                    raise ValueError(f'Invalid OpenVPN remote port: {parts[2]}')
                port = int(parts[2])
            proto = parts[3].lower() if len(parts) >= 4 else ''
            if proto and proto not in ('udp', 'tcp', 'udp4', 'udp6', 'tcp4', 'tcp6', 'tcp-client'):
                raise ValueError(f'Invalid OpenVPN remote protocol: {proto}')
            remotes.append(f'{host}:{port}')
            clean.append(' '.join(['remote', host, str(port)] + ([proto] if proto else [])))
            continue

        if any(q in stripped for q in ('`', '$(')):
            raise ValueError(f'Unsafe token on line {line_no}')
        clean.append(stripped)

    if in_block:
        raise ValueError(f'Unclosed <{in_block}> block in OpenVPN config')
    if not remotes:
        raise ValueError('OpenVPN config must include at least one remote host')
    if not has_ca:
        raise ValueError('OpenVPN config must contain an inline <ca>...</ca> certificate block')

    header = []
    if not has_client:
        header.append('client')
    header.extend(['dev tun0', 'dev-type tun', 'nobind', 'auth-nocache'])
    return {
        'canonical': '\n'.join(header + clean) + '\n',
        'endpoint': remotes[0],
        'needs_auth': has_auth_directive,
    }


def _is_ip(text):
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def vpn_dir(desk):
    root = desk.state / 'vpn'
    root.mkdir(mode=0o700, exist_ok=True)
    prof = root / 'profiles'
    prof.mkdir(mode=0o700, exist_ok=True)
    return prof


def status_file(desk):
    custom = desk.config.get('vpn_status_file')
    return Path(custom) if custom else STATUS_FILE_DEFAULT


def redact_vpn_text(text):
    out = []
    in_secret_block = False
    for line in str(text or '').splitlines():
        lo = line.strip().lower()
        if lo in ('<key>', '<tls-auth>', '<tls-crypt>', '<tls-crypt-v2>'):
            in_secret_block = True
            out.append(line + ' [redacted]')
            continue
        if lo in ('</key>', '</tls-auth>', '</tls-crypt>', '</tls-crypt-v2>'):
            in_secret_block = False
            out.append(line)
            continue
        if in_secret_block:
            continue
        if re.match(r'^\s*(PrivateKey|PresharedKey)\s*=', line, flags=re.I):
            k = line.split('=', 1)[0].strip()
            out.append(f'{k} = [redacted]')
            continue
        out.append(sanitized(line))
    return '\n'.join(out)


def engines():
    wg = shutil.which('wg') or '/usr/bin/wg'
    wg_quick = shutil.which('wg-quick') or '/usr/bin/wg-quick'
    ovpn = shutil.which('openvpn') or '/usr/sbin/openvpn'
    ip_bin = shutil.which('ip') or '/usr/sbin/ip'
    has_wg = Path(wg).is_file() and Path(wg_quick).is_file()
    has_ovpn = Path(ovpn).is_file()
    has_tun = Path('/dev/net/tun').exists()
    return {
        'wireguard': has_wg,
        'openvpn': has_ovpn,
        'tun': has_tun,
        'ip': Path(ip_bin).is_file(),
    }


def _read_runtime_status(desk):
    path = status_file(desk)
    try:
        if path.is_file() and not path.is_symlink():
            data = json.loads(path.read_text())
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {'state': 'disconnected', 'enabled': False, 'interface': '', 'virtual_ips': [], 'endpoint': '', 'dns': [], 'error': ''}


def _interface_live_stats(iface):
    """Read kernel RX/TX bytes and compute instantaneous B/s from process cache."""
    if not iface or not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}', str(iface)):
        return {'rx_bytes': 0, 'tx_bytes': 0, 'rx_bps': 0, 'tx_bps': 0}
    base = Path('/sys/class/net') / iface / 'statistics'
    try:
        rx = int((base / 'rx_bytes').read_text().strip())
        tx = int((base / 'tx_bytes').read_text().strip())
    except (OSError, ValueError):
        return {'rx_bytes': 0, 'tx_bytes': 0, 'rx_bps': 0, 'tx_bps': 0}
    now_m = time.monotonic()
    prev = _RATE_CACHE.get(iface)
    rx_bps = tx_bps = 0
    if prev:
        dt = now_m - prev['t']
        if 0.2 <= dt <= 60:
            rx_bps = max(0, int((rx - prev['rx']) / dt))
            tx_bps = max(0, int((tx - prev['tx']) / dt))
    _RATE_CACHE[iface] = {'t': now_m, 'rx': rx, 'tx': tx}
    return {'rx_bytes': rx, 'tx_bytes': tx, 'rx_bps': rx_bps, 'tx_bps': tx_bps}


def _parse_geo_payload(src, data):
    if not isinstance(data, dict):
        return None
    if src == 'ipwho.is':
        if data.get('success') is False:
            return None
        conn = data.get('connection') if isinstance(data.get('connection'), dict) else {}
        tz = data.get('timezone') if isinstance(data.get('timezone'), dict) else {}
        asn_num = conn.get('asn')
        return {
            'ip': str(data.get('ip') or '')[:64],
            'city': str(data.get('city') or '')[:80],
            'region': str(data.get('region') or '')[:80],
            'country': str(data.get('country') or '')[:80],
            'country_code': str(data.get('country_code') or '')[:8].upper(),
            'isp': str(conn.get('isp') or conn.get('org') or '')[:120],
            'asn': f'AS{asn_num}' if asn_num else '',
            'timezone': str(tz.get('id') or '')[:80],
            'source': src,
        }
    if src == 'ipapi.co':
        if data.get('error'):
            return None
        return {
            'ip': str(data.get('ip') or '')[:64],
            'city': str(data.get('city') or '')[:80],
            'region': str(data.get('region') or '')[:80],
            'country': str(data.get('country_name') or data.get('country') or '')[:80],
            'country_code': str(data.get('country_code') or '')[:8].upper(),
            'isp': str(data.get('org') or '')[:120],
            'asn': str(data.get('asn') or '')[:32],
            'timezone': str(data.get('timezone') or '')[:80],
            'source': src,
        }
    if src == 'ipinfo.io':
        if not data.get('ip'):
            return None
        org = str(data.get('org') or '')[:120]
        asn = ''
        isp = org
        if org.startswith('AS') and ' ' in org:
            asn, isp = org.split(' ', 1)
        return {
            'ip': str(data.get('ip') or '')[:64],
            'city': str(data.get('city') or '')[:80],
            'region': str(data.get('region') or '')[:80],
            'country': str(data.get('country') or '')[:80],
            'country_code': str(data.get('country') or '')[:8].upper(),
            'isp': isp,
            'asn': asn,
            'timezone': str(data.get('timezone') or '')[:80],
            'source': src,
        }
    return None


def _http_json(url, timeout=3):
    req = urllib.request.Request(url, headers={'User-Agent': 'ZDL/3.4', 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(65536).decode('utf-8', 'replace'))


def lookup_geo(desk, force=False):
    """Fetch public exit IP, city/country, and ISP through active tunnel with bounded positive & negative caching."""
    rt = _read_runtime_status(desk)
    state = rt.get('state', 'disconnected')
    if state != 'connected':
        _GEO_CACHE.pop(str(desk.state), None)
        return {'error': 'VPN is not connected'}

    cache_key = str(desk.state)
    cached = _GEO_CACHE.get(cache_key)
    conn_token = f"{rt.get('profile_id', '')}:{rt.get('connected_at', 0)}"
    now_t = time.time()
    if not force and cached and cached.get('conn_token') == conn_token:
        age = now_t - cached.get('checked_at', 0)
        ttl = 30 if cached.get('negative') else 60
        if age < ttl:
            return dict(cached['data'])

    providers = (
        ('ipwho.is', 'https://ipwho.is/'),
        ('ipapi.co', 'https://ipapi.co/json/'),
        ('ipinfo.io', 'https://ipinfo.io/json'),
    )
    last_err = 'Location lookup unavailable'
    for src, url in providers:
        try:
            raw = _http_json(url, timeout=3)
            parsed = _parse_geo_payload(src, raw)
            if parsed and parsed.get('ip'):
                parsed['checked_at'] = now_t
                parsed['error'] = ''
                _GEO_CACHE[cache_key] = {'conn_token': conn_token, 'checked_at': now_t, 'negative': False, 'data': parsed}
                return dict(parsed)
        except Exception as exc:
            last_err = str(exc)[:180] or 'Geo lookup failed'

    err_obj = {'ip': '', 'city': '', 'region': '', 'country': '', 'country_code': '', 'isp': '', 'asn': '', 'timezone': '', 'checked_at': now_t, 'source': '', 'error': last_err}
    _GEO_CACHE[cache_key] = {'conn_token': conn_token, 'checked_at': now_t, 'negative': True, 'data': err_obj}
    return err_obj


def list_profiles(desk):
    ensure_schema(desk.db)
    active = str(desk.get_setting('vpn_active_profile', '') or '')
    rows = desk.rows('SELECT * FROM vpn_profiles ORDER BY updated DESC, name ASC')
    pdir = vpn_dir(desk)
    out = []
    for r in rows:
        conf_path = pdir / f"{r['id']}.conf"
        out.append({
            'id': r['id'],
            'name': r['name'],
            'protocol': r['protocol'],
            'endpoint': r['endpoint'],
            'has_auth': bool(r['has_auth']),
            'preserve_lan': bool(r['preserve_lan']),
            'use_vpn_dns': bool(r['use_vpn_dns']),
            'auto_connect': bool(r['auto_connect']),
            'active': r['id'] == active,
            'config_saved': conf_path.is_file(),
            'created': r['created'],
            'updated': r['updated'],
        })
    return out


def save_profile(desk, data):
    ensure_schema(desk.db)
    op = str(data.get('action') or 'save').strip()
    pdir = vpn_dir(desk)
    rt = _read_runtime_status(desk)
    desired = desk.get_setting('vpn_desired', {}) or {}
    active_conn_id = rt.get('profile_id', '') if rt.get('state') in ('connected', 'connecting') else ''

    if op == 'select':
        pid = str(data.get('id') or '').strip()
        if not PROFILE_ID_RE.fullmatch(pid):
            raise ValueError('Invalid VPN profile ID')
        rows = desk.rows('SELECT id FROM vpn_profiles WHERE id=?', (pid,))
        if not rows:
            raise ValueError('VPN profile not found')
        desk.set_setting('vpn_active_profile', pid)
        return {'selected': pid}

    if op == 'delete':
        pid = str(data.get('id') or '').strip()
        if not PROFILE_ID_RE.fullmatch(pid):
            raise ValueError('Invalid VPN profile ID')
        if pid == active_conn_id or (desired.get('enabled') and desired.get('profile_id') == pid):
            raise ValueError('Disconnect the active VPN profile before deleting it')
        desk.write('DELETE FROM vpn_profiles WHERE id=?', (pid,))
        for suffix in ('.conf', '.auth'):
            (pdir / (pid + suffix)).unlink(missing_ok=True)
        if desk.get_setting('vpn_active_profile', '') == pid:
            rem = desk.rows('SELECT id FROM vpn_profiles ORDER BY updated DESC LIMIT 1')
            desk.set_setting('vpn_active_profile', rem[0]['id'] if rem else '')
        return {'deleted': pid}

    if op != 'save':
        raise ValueError('Unsupported VPN profile action')

    name = str(data.get('name') or '').strip()[:64]
    if not name:
        raise ValueError('Enter a profile name')
    proto = str(data.get('protocol') or 'wireguard').strip().lower()
    if proto not in ('wireguard', 'openvpn'):
        raise ValueError('Protocol must be wireguard or openvpn')

    raw_pid = str(data.get('id') or '').strip()
    existing = None
    if raw_pid:
        if not PROFILE_ID_RE.fullmatch(raw_pid):
            raise ValueError('Invalid VPN profile ID')
        rows = desk.rows('SELECT * FROM vpn_profiles WHERE id=?', (raw_pid,))
        if not rows:
            raise ValueError('VPN profile not found')
        existing = rows[0]
        pid = raw_pid
    else:
        pid = _slug_id(name)

    mode = str(data.get('input_mode') or 'text').strip().lower()
    config_text = str(data.get('config') or '')
    conf_path = pdir / f'{pid}.conf'
    auth_path = pdir / f'{pid}.auth'

    if proto == 'wireguard':
        if mode == 'fields':
            parsed = build_wireguard(data.get('fields') or {})
        elif config_text.strip():
            parsed = parse_wireguard(config_text)
        elif existing and conf_path.is_file() and existing['protocol'] == 'wireguard':
            parsed = parse_wireguard(conf_path.read_text())
        else:
            raise ValueError('Paste a WireGuard .conf file or enter interface/peer fields')
        has_auth = 0
        auth_path.unlink(missing_ok=True)
    else:
        if config_text.strip():
            parsed = parse_openvpn(config_text)
        elif existing and conf_path.is_file() and existing['protocol'] == 'openvpn':
            parsed = parse_openvpn(conf_path.read_text())
        else:
            raise ValueError('Upload or paste an OpenVPN .ovpn profile')

        clear_auth = bool(data.get('clear_auth'))
        username = str(data.get('username') or '').strip()
        password = str(data.get('password') or '')
        if clear_auth:
            auth_path.unlink(missing_ok=True)
            has_auth = 0
        elif username or password:
            if not username or not password:
                raise ValueError('Enter both OpenVPN username and password')
            if '\n' in username or '\n' in password or '\r' in username or '\r' in password:
                raise ValueError('Invalid characters in OpenVPN credentials')
            tmp_a = pdir / (pid + '.auth.tmp')
            tmp_a.write_text(f'{username}\n{password}\n')
            tmp_a.chmod(0o600)
            os.replace(tmp_a, auth_path)
            has_auth = 1
        elif auth_path.is_file():
            has_auth = 1
        else:
            has_auth = 0
            if parsed.get('needs_auth'):
                raise ValueError('This OpenVPN profile uses auth-user-pass; enter your username and password')

    preserve_lan = 1 if data.get('preserve_lan', True) else 0
    use_vpn_dns = 1 if data.get('use_vpn_dns', True) else 0
    auto_connect = 1 if data.get('auto_connect', False) else 0

    tmp_c = pdir / (pid + '.conf.tmp')
    tmp_c.write_text(parsed['canonical'])
    tmp_c.chmod(0o600)
    os.replace(tmp_c, conf_path)

    now_t = time.time()
    created = existing['created'] if existing else now_t
    desk.write(
        '''INSERT OR REPLACE INTO vpn_profiles
           (id, name, protocol, endpoint, has_auth, preserve_lan, use_vpn_dns, auto_connect, created, updated)
           VALUES (?,?,?,?,?,?,?,?,?,?)''',
        (pid, name, proto, parsed.get('endpoint', ''), has_auth, preserve_lan, use_vpn_dns, auto_connect, created, now_t),
    )
    if not desk.get_setting('vpn_active_profile', '') or not existing:
        desk.set_setting('vpn_active_profile', pid)
    return {'id': pid, 'name': name, 'protocol': proto, 'endpoint': parsed.get('endpoint', '')}


def _trigger_apply(desk):
    """Run root helper synchronously or trigger zedair-vpn.service via Polkit."""
    hook = getattr(desk, '_vpn_apply_hook', None)
    if callable(hook):
        return hook()
    try:
        res = subprocess.run(
            ['/usr/bin/systemctl', '--no-ask-password', 'start', 'zedair-vpn.service'],
            capture_output=True, text=True, timeout=25,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or '').strip()
            raise ValueError(err or 'Failed to apply VPN state via zedair-vpn.service')
    except FileNotFoundError:
        raise ValueError('VPN system service is unavailable on this host. Run sudo bash /opt/zedair/upgrade.sh on Ubuntu/Debian.')


def toggle(desk, data):
    ensure_schema(desk.db)
    enabled = bool(data.get('enabled'))
    pid = str(data.get('profile_id') or desk.get_setting('vpn_active_profile', '') or '').strip()
    if enabled:
        if not pid or not PROFILE_ID_RE.fullmatch(pid):
            raise ValueError('Select or add a VPN profile before enabling')
        rows = desk.rows('SELECT * FROM vpn_profiles WHERE id=?', (pid,))
        if not rows:
            raise ValueError('Selected VPN profile not found')
        prof = rows[0]
        if not (vpn_dir(desk) / f'{pid}.conf').is_file():
            raise ValueError('VPN profile configuration file is missing')
        desk.set_setting('vpn_active_profile', pid)
        if not getattr(desk, '_vpn_apply_hook', None):
            eng = engines()
            if prof['protocol'] == 'wireguard' and not eng['wireguard']:
                raise ValueError('WireGuard tools are not installed. Run: sudo apt install -y wireguard-tools')
            if prof['protocol'] == 'openvpn' and (not eng['openvpn'] or not eng['tun']):
                raise ValueError('OpenVPN or /dev/net/tun is unavailable. Run: sudo apt install -y openvpn')
    else:
        _GEO_CACHE.pop(str(desk.state), None)

    desired = {
        'enabled': enabled,
        'profile_id': pid,
        'nonce': secrets.token_hex(8),
        'requested_at': time.time(),
    }
    desk.set_setting('vpn_desired', desired)
    _trigger_apply(desk)

    if enabled:
        rt = _read_runtime_status(desk)
        if rt.get('state') == 'error' and rt.get('error'):
            raise ValueError(rt['error'])
        geo = lookup_geo(desk, force=True) if rt.get('state') == 'connected' else None
        return full_status(desk, refresh_geo=False, _geo_override=geo)
    return full_status(desk, refresh_geo=False)


def summary(desk):
    """Fast, lock-safe, zero-network status for Desk.snapshot()."""
    try:
        rows = desk.rows('SELECT id, name, protocol FROM vpn_profiles')
    except Exception:
        with desk.lock:
            ensure_schema(desk.db)
        rows = desk.rows('SELECT id, name, protocol FROM vpn_profiles')
    if not rows:
        return {'configured': False, 'enabled': False, 'status': 'disconnected', 'profile_name': '', 'protocol': '', 'country_code': '', 'location': ''}
    rt = _read_runtime_status(desk)
    cached_geo = (_GEO_CACHE.get(str(desk.state)) or {}).get('data') or {}
    loc_parts = [p for p in (cached_geo.get('city'), cached_geo.get('country_code') or cached_geo.get('country')) if p]
    state = rt.get('state', 'disconnected')
    active_id = rt.get('profile_id') or str(desk.get_setting('vpn_active_profile', '') or '')
    match = next((r for r in rows if r['id'] == active_id), None)
    return {
        'configured': True,
        'enabled': state in ('connected', 'connecting'),
        'status': state,
        'profile_id': active_id,
        'profile_name': rt.get('profile_name') or (match['name'] if match else ''),
        'protocol': rt.get('protocol') or (match['protocol'] if match else ''),
        'country_code': cached_geo.get('country_code', '') if state == 'connected' else '',
        'location': ', '.join(loc_parts) if state == 'connected' else '',
    }


def _direct_speed_baseline(desk):
    for row in desk.speedtest.history():
        if row.get('status') == 'done' and not row.get('vpn_active') and row.get('download_mbps') is not None:
            return {
                'download_mbps': row['download_mbps'],
                'upload_mbps': row.get('upload_mbps'),
                'ping_ms': row.get('ping_ms') or row.get('latency_ms'),
                'finished': row.get('finished'),
                'server': row.get('server', ''),
            }
    return None


def full_status(desk, refresh_geo=False, _geo_override=None):
    profiles = list_profiles(desk)
    rt = _read_runtime_status(desk)
    state = rt.get('state', 'disconnected')
    active_id = str(desk.get_setting('vpn_active_profile', '') or '')
    active_prof = next((p for p in profiles if p['id'] == (rt.get('profile_id') or active_id)), None)
    if _geo_override is not None:
        geo = _geo_override
    elif state == 'connected':
        geo = lookup_geo(desk, force=refresh_geo)
    else:
        geo = None
    traffic = _interface_live_stats(rt.get('interface', '')) if state == 'connected' else {'rx_bytes': 0, 'tx_bytes': 0, 'rx_bps': 0, 'tx_bps': 0}

    return {
        'engines': engines(),
        'enabled': state in ('connected', 'connecting'),
        'status': state,
        'active_profile': active_id,
        'profile': active_prof,
        'profiles': profiles,
        'runtime': {
            'interface': rt.get('interface', ''),
            'protocol': rt.get('protocol', active_prof['protocol'] if active_prof else ''),
            'profile_id': rt.get('profile_id', ''),
            'profile_name': rt.get('profile_name', active_prof['name'] if active_prof else ''),
            'virtual_ips': rt.get('virtual_ips', []),
            'endpoint': rt.get('endpoint', active_prof['endpoint'] if active_prof else ''),
            'dns': rt.get('dns', []),
            'connected_at': rt.get('connected_at'),
            'handshake_at': rt.get('handshake_at'),
            'lan_preserved': bool(rt.get('lan_preserved', True)),
            'error': rt.get('error', ''),
            'log': redact_vpn_text(rt.get('log', ''))[-3000:],
        },
        'geo': geo,
        'traffic': traffic,
        'speedtest': desk.speedtest.snapshot(),
        'direct_baseline': _direct_speed_baseline(desk),
    }


def speedtest_context(desk):
    """Metadata attached to SpeedTest reports started while VPN is connected."""
    rt = _read_runtime_status(desk)
    if rt.get('state') != 'connected':
        return {'vpn_active': False, 'vpn_profile': '', 'vpn_protocol': '', 'vpn_location': ''}
    geo = (_GEO_CACHE.get(str(desk.state)) or {}).get('data') or {}
    loc = ', '.join(p for p in (geo.get('city'), geo.get('country_code') or geo.get('country')) if p)
    return {
        'vpn_active': True,
        'vpn_profile': rt.get('profile_name', ''),
        'vpn_protocol': rt.get('protocol', ''),
        'vpn_location': loc,
    }
