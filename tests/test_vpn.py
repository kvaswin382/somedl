"""Unit and HTTP API tests for ZDL v3.3.0 VPN manager (WireGuard, OpenVPN, LAN bypass, Speed check)."""
import base64
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import speedcheck
import vpn
import vpn_control
from server import Desk, Handler, Server, digest

WG_PRIV = base64.b64encode(b'1' * 32).decode()
WG_PUB = base64.b64encode(b'2' * 32).decode()
WG_PSK = base64.b64encode(b'3' * 32).decode()

VALID_WG = f"""[Interface]
PrivateKey = {WG_PRIV}
Address = 10.66.0.2/32
DNS = 10.64.0.1

[Peer]
PublicKey = {WG_PUB}
PresharedKey = {WG_PSK}
Endpoint = nl.vpn.example:51820
AllowedIPs = 0.0.0.0/0, ::/0
PersistentKeepalive = 25
"""

VALID_OVPN = """client
dev tun
proto udp
remote us-east.vpn.example 1194 udp
resolv-retry infinite
nobind
persist-key
persist-tun
remote-cert-tls server
cipher AES-256-GCM
auth-user-pass
setenv CLIENT_CERT 0
<ca>
-----BEGIN CERTIFICATE-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA
-----END CERTIFICATE-----
</ca>
<key>
-----BEGIN PRIVATE KEY-----
SECRET-OPENVPN-PRIVATE-KEY
-----END PRIVATE KEY-----
</key>
"""


class VpnTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / 'ssd/Zedair').mkdir(parents=True)
        self.status_path = root / 'vpn-runtime.json'
        self.desk = Desk({
            'state': str(root / 'state'),
            'mount': str(root / 'ssd'),
            'require_mount': False,
            'setup_key_hash': digest('test-setup-key'),
            'vpn_status_file': str(self.status_path),
        })
        self.desk.rpc.call = lambda *a, **k: {'torrents': []}
        self.server = None
        self.thread = None

    def tearDown(self):
        vpn._GEO_CACHE.clear()
        vpn._RATE_CACHE.clear()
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

    def test_version_semver_and_wireguard_parser(self):
        snap = self.desk.snapshot()
        self.assertEqual(snap['version'], '3.3.0')
        self.assertEqual(snap['about']['semver'], {'major': 3, 'minor': 3, 'patch': 0})

        parsed = vpn.parse_wireguard(VALID_WG)
        self.assertEqual(parsed['endpoint'], 'nl.vpn.example:51820')
        self.assertEqual(parsed['dns'], ['10.64.0.1'])

        built = vpn.build_wireguard({
            'private_key': WG_PRIV,
            'address': '10.66.0.2/32',
            'dns': '1.1.1.1',
            'public_key': WG_PUB,
            'preshared_key': WG_PSK,
            'endpoint': '[2001:db8::1]:51820',
            'allowed_ips': '0.0.0.0/0, ::/0',
            'keepalive': '25',
        })
        self.assertEqual(built['endpoint'], '[2001:db8::1]:51820')

        # Reject command execution hooks and malformed keys
        for bad in (
            VALID_WG + '\nPostUp = rm -rf /\n',
            VALID_WG + '\nPreDown = touch /tmp/pwn\n',
            VALID_WG.replace(WG_PRIV, 'not-a-valid-key'),
            VALID_WG.replace('nl.vpn.example:51820', 'bad host:99999'),
        ):
            with self.subTest(bad=bad[:40]), self.assertRaises(ValueError):
                vpn.parse_wireguard(bad)

    def test_openvpn_parser_security_and_redaction(self):
        parsed = vpn.parse_openvpn(VALID_OVPN)
        self.assertEqual(parsed['endpoint'], 'us-east.vpn.example:1194')
        self.assertTrue(parsed['needs_auth'])
        self.assertNotIn('auth-user-pass', parsed['canonical'])
        self.assertIn('auth-nocache', parsed['canonical'])

        redacted = vpn.redact_vpn_text(VALID_WG + '\n' + VALID_OVPN)
        self.assertNotIn(WG_PRIV, redacted)
        self.assertNotIn(WG_PSK, redacted)
        self.assertNotIn('SECRET-OPENVPN-PRIVATE-KEY', redacted)

        # Reject arbitrary scripts, plugins, and external key paths
        for bad_line in (
            'script-security 2\nup /tmp/evil.sh\n',
            'plugin /usr/lib/evil.so\n',
            'ca /etc/passwd\n',
            'setenv MYVAR pwn\n',
            'down /bin/sh\n',
        ):
            with self.subTest(bad=bad_line), self.assertRaises(ValueError):
                vpn.parse_openvpn(VALID_OVPN + '\n' + bad_line)

    def test_profile_persistence_and_secret_isolation(self):
        saved_wg = vpn.save_profile(self.desk, {
            'action': 'save',
            'name': 'Netherlands WG',
            'protocol': 'wireguard',
            'config': VALID_WG,
            'preserve_lan': True,
            'use_vpn_dns': True,
            'auto_connect': False,
        })
        self.assertEqual(saved_wg['protocol'], 'wireguard')

        saved_ovpn = vpn.save_profile(self.desk, {
            'action': 'save',
            'name': 'US OpenVPN',
            'protocol': 'openvpn',
            'config': VALID_OVPN,
            'username': 'vpn-user',
            'password': 'vpn-secret-password',
        })
        self.assertEqual(saved_ovpn['protocol'], 'openvpn')

        auth_file = vpn.vpn_dir(self.desk) / f"{saved_ovpn['id']}.auth"
        self.assertTrue(auth_file.is_file())
        self.assertEqual(auth_file.stat().st_mode & 0o777, 0o600)

        status = vpn.full_status(self.desk)
        dumped = json.dumps(status)
        self.assertNotIn(WG_PRIV, dumped)
        self.assertNotIn('SECRET-OPENVPN-PRIVATE-KEY', dumped)
        self.assertNotIn('vpn-secret-password', dumped)

    def test_lan_preservation_and_vpn_control_helpers(self):
        calls = []
        rules_path = Path(self.tmp.name) / 'lan-rules.json'

        def fake_run(cmd, check=True, timeout=20):
            c = [str(x) for x in cmd]
            calls.append(c)
            if c[-2:] == ['route', 'show']:
                return SimpleNamespace(returncode=0, stdout=json.dumps([{'dst': 'default', 'gateway': '192.168.1.1', 'dev': 'eth0'}]), stderr='')
            if c[-2:] == ['addr', 'show']:
                return SimpleNamespace(returncode=0, stdout=json.dumps([{'ifname': 'eth0', 'addr_info': [{'family': 'inet', 'local': '192.168.1.50', 'prefixlen': 24}]}]), stderr='')
            return SimpleNamespace(returncode=0, stdout='', stderr='')

        with patch.object(vpn_control, '_run', side_effect=fake_run), patch.object(vpn_control, 'LAN_RULES_FILE', rules_path):
            ctx = vpn_control.detect_lan_context()
            self.assertEqual(ctx['default_gw'], '192.168.1.1')
            self.assertTrue(vpn_control.apply_lan_preservation(ctx))
            self.assertTrue(any('192.168.1.50/32' in c and '51821' in c for c in calls))
            vpn_control.clear_lan_preservation()
            self.assertFalse(rules_path.exists())
            self.assertTrue(any('flush' in c and '51821' in c for c in calls))

    def test_http_vpn_lifecycle_geo_and_speedtest_tagging(self):
        fake_speed = Path(self.tmp.name) / 'fake-speedtest'
        fake_speed.write_text(
            '#!/bin/sh\n'
            'echo \'{"type":"result","download":{"bandwidth":17812500,"bytes":50000000,"elapsed":2800},"upload":{"bandwidth":6250000,"bytes":20000000,"elapsed":3200},"ping":{"latency":24.5,"jitter":3.1},"server":{"name":"Amsterdam WG Server","location":"Amsterdam, NL","id":"123"},"isp":"Datacenter ISP"}\'\n'
        )
        fake_speed.chmod(0o755)
        self.desk.speedtest.binary = str(fake_speed)
        self.desk.set_setting('speed_history', [{
            'id': 'direct1', 'status': 'done', 'engine': 'ookla', 'finished': 1000,
            'download_mbps': 200.0, 'upload_mbps': 100.0, 'ping_ms': 10.0,
            'server': 'Direct Local', 'vpn_active': False,
        }])

        def apply_hook():
            desired = self.desk.get_setting('vpn_desired', {})
            prof_rows = self.desk.rows('SELECT * FROM vpn_profiles WHERE id=?', (desired.get('profile_id', ''),))
            prof = prof_rows[0] if prof_rows else {}
            if desired.get('enabled'):
                payload = {
                    'state': 'connected', 'enabled': True, 'protocol': prof.get('protocol', 'wireguard'),
                    'profile_id': prof.get('id', ''), 'profile_name': prof.get('name', ''),
                    'interface': 'wg0', 'virtual_ips': ['10.66.0.2/32'], 'endpoint': prof.get('endpoint', ''),
                    'dns': ['10.64.0.1'], 'lan_preserved': True, 'connected_at': time.time() - 5,
                    'handshake_at': time.time() - 2, 'error': '', 'log': 'wg-quick up ok',
                }
            else:
                payload = {'state': 'disconnected', 'enabled': False, 'interface': '', 'virtual_ips': [], 'endpoint': '', 'dns': [], 'lan_preserved': True, 'error': '', 'log': 'disconnected'}
            self.status_path.write_text(json.dumps(payload))
        self.desk._vpn_apply_hook = apply_hook

        port = self._start_http()
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        conn.request('POST', '/api/setup', body=json.dumps({
            'setup_key': 'test-setup-key', 'username': 'owner', 'password': 'super-secure-password',
        }), headers={'Content-Type': 'application/json'})
        r = conn.getresponse()
        cookie = r.getheader('Set-Cookie').split(';', 1)[0]
        csrf = json.loads(r.read())['csrf']

        # Unauthorized & missing CSRF blocked
        conn.request('GET', '/api/vpn')
        self.assertEqual(conn.getresponse().status, 401)
        conn.getresponse() if False else None

        conn.request('POST', '/api/vpn/toggle', body=json.dumps({'enabled': True}), headers={'Content-Type': 'application/json', 'Cookie': cookie})
        self.assertEqual(conn.getresponse().status, 403)

        # Save WireGuard profile
        conn.request('POST', '/api/vpn/profile', body=json.dumps({
            'action': 'save', 'name': 'NL WireGuard', 'protocol': 'wireguard', 'config': VALID_WG,
        }), headers={'Content-Type': 'application/json', 'Cookie': cookie, 'X-Zedair-CSRF': csrf})
        rp = conn.getresponse()
        saved = json.loads(rp.read())
        self.assertEqual(rp.status, 200)
        pid = saved['result']['id']

        # Speedtest over VPN refused while disconnected
        conn.request('POST', '/api/vpn/speedtest', body=json.dumps({'action': 'start', 'accept_terms': True}),
                     headers={'Content-Type': 'application/json', 'Cookie': cookie, 'X-Zedair-CSRF': csrf})
        rs_off = conn.getresponse()
        rs_off.read()
        self.assertEqual(rs_off.status, 409)

        # Enable VPN -> geo lookup -> location & ISP populated
        geo_sample = {'success': True, 'ip': '185.199.10.20', 'city': 'Amsterdam', 'region': 'North Holland',
                      'country': 'Netherlands', 'country_code': 'NL', 'connection': {'isp': '31173 Services AB', 'asn': 39351},
                      'timezone': {'id': 'Europe/Amsterdam'}}
        with patch('vpn._http_json', return_value=geo_sample):
            conn.request('POST', '/api/vpn/toggle', body=json.dumps({'enabled': True, 'profile_id': pid}),
                         headers={'Content-Type': 'application/json', 'Cookie': cookie, 'X-Zedair-CSRF': csrf})
            rt = conn.getresponse()
            tog = json.loads(rt.read())
        self.assertEqual(rt.status, 200)
        self.assertTrue(tog['vpn']['enabled'])
        self.assertEqual(tog['vpn']['geo']['country_code'], 'NL')
        self.assertEqual(tog['vpn']['geo']['city'], 'Amsterdam')

        # Cannot delete active connected profile
        conn.request('POST', '/api/vpn/profile', body=json.dumps({'action': 'delete', 'id': pid}),
                     headers={'Content-Type': 'application/json', 'Cookie': cookie, 'X-Zedair-CSRF': csrf})
        rdel = conn.getresponse()
        rdel.read()
        self.assertEqual(rdel.status, 400)

        # Run VPN connection speed test
        conn.request('POST', '/api/vpn/speedtest', body=json.dumps({'action': 'start', 'accept_terms': True}),
                     headers={'Content-Type': 'application/json', 'Cookie': cookie, 'X-Zedair-CSRF': csrf})
        rsp = conn.getresponse()
        rsp.read()
        self.assertEqual(rsp.status, 200)
        self.desk.speedtest.thread.join(10)

        conn.request('GET', '/api/vpn', headers={'Cookie': cookie})
        rv = conn.getresponse()
        vpn_data = json.loads(rv.read())
        self.assertEqual(vpn_data['speedtest']['status'], 'done')
        self.assertAlmostEqual(vpn_data['speedtest']['download_mbps'], 142.5, places=1)
        self.assertTrue(vpn_data['speedtest']['history'][0]['vpn_active'])
        self.assertEqual(vpn_data['speedtest']['history'][0]['vpn_location'], 'Amsterdam, NL')
        self.assertIsNotNone(vpn_data['direct_baseline'])

        csv_bytes = speedcheck.history_csv(self.desk.speedtest.history()).decode('utf-8-sig')
        self.assertIn('VPN (wireguard: Amsterdam, NL)', csv_bytes)

        # Disable VPN
        conn.request('POST', '/api/vpn/toggle', body=json.dumps({'enabled': False}),
                     headers={'Content-Type': 'application/json', 'Cookie': cookie, 'X-Zedair-CSRF': csrf})
        r_off = conn.getresponse()
        off_data = json.loads(r_off.read())
        self.assertFalse(off_data['vpn']['enabled'])
        conn.close()
