#!/usr/bin/env python3
"""Advertise zed.local using Avahi and forward HTTP port 80 to the existing ZDL service."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import time

MARKER='# Managed by ZDL\n'
LEGACY_MARKERS=('# Managed by ZDL\n','# Managed by Zedair Download Desk\n')
AVAHI=Path('/etc/avahi/avahi-daemon.conf')
SYSTEMD=Path('/etc/systemd/system')


def avahi_config(text, interface=None):
    if interface is not None and not re.fullmatch(r'[A-Za-z0-9_.:-]{1,15}', interface):
        raise ValueError("Invalid network interface name")
    settings=['host-name=zed','host-name-from-machine-id=no','domain-name=local']
    keys=['host-name','host-name-from-machine-id','domain-name']
    if interface:
        settings.append('allow-interfaces='+interface);keys.append('allow-interfaces')
        for line in text.splitlines():
            if re.match(r'\s*deny-interfaces\s*=',line) and interface in line.split('=',1)[1].strip().split(','):
                raise ValueError("Selected interface is excluded by deny-interfaces; review Avahi configuration first")
    lines=text.splitlines();out=[];inside=False;found=False
    for line in lines:
        if re.match(r'\s*\[',line):
            inside=line.strip()=='[server]'
            out.append(line)
            if inside:
                found=True;out.extend(settings)
        elif inside and re.match(r'\s*#?\s*('+ '|'.join(keys) +r')\s*=',line):
            continue
        else:out.append(line)
    if not found:out.extend(['[server]',*settings])
    return '\n'.join(out)+'\n'


def units(binary, host, port):
    address=f'[{host}]:{port}' if ':' in host else f'{host}:{port}'
    return {
        'zedair-local.socket':MARKER+'''[Unit]
Description=ZDL local HTTP port
[Socket]
ListenStream=80
BindIPv6Only=both
NoDelay=true
[Install]
WantedBy=sockets.target
''',
        'zedair-local.service':MARKER+f'''[Unit]
Description=ZDL local HTTP forwarder
Requires=zedair.service
After=zedair.service
[Service]
ExecStart={binary} {address}
DynamicUser=true
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
MemoryMax=32M
'''}


def run(*args):return subprocess.run(args,check=True)


def repair_mdns(interface):
    """Repair only name advertising; do not touch HTTP, routes or downloads."""
    if not interface or interface not in {name for _,name in socket.if_nameindex()}:
        raise ValueError('Select an existing LAN interface with --interface (see ip -br address)')
    if interface=='lo':raise ValueError('Select a LAN interface, not loopback')
    original=AVAHI.read_text()
    updated=avahi_config(original,interface)
    backup=AVAHI.with_name('avahi-daemon.conf.zedair-before-mdns-repair')
    if not backup.exists():shutil.copy2(AVAHI,backup)
    try:
        AVAHI.write_text(updated)
        run('systemctl','restart','avahi-daemon')
        run('systemctl','is-active','--quiet','avahi-daemon')
    except Exception:
        AVAHI.write_text(original)
        subprocess.run(['systemctl','restart','avahi-daemon'],check=False)
        raise
    # An active daemon can have silently renamed itself after a conflict.
    time.sleep(3)
    result=subprocess.run(['busctl','--system','--timeout=5','call',
        'org.freedesktop.Avahi','/','org.freedesktop.Avahi.Server','GetHostNameFqdn'],
        capture_output=True,text=True,timeout=8)
    if result.returncode or result.stdout.strip()!='s "zed.local"':
        raise RuntimeError('Avahi restarted, but zed.local was not confirmed. Inspect journalctl -u avahi-daemon -n 30; another device or mDNS responder may own the name. Interface selection was retained. Backup: '+str(backup))
    print('Avahi advertises zed.local on '+interface+'. Open http://zed.local from your LAN.')
    print('Wi-Fi, Ethernet, downloads and the HTTP forwarder were not restarted. If Ethernet is disconnected, name advertising on it stops.')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repair-mdns',action='store_true',help='Repair only Avahi name advertising on one LAN interface')
    parser.add_argument('--interface',help='LAN interface for --repair-mdns; does not disable other connections')
    args=parser.parse_args()
    if os.geteuid()!=0:raise SystemExit('Run: sudo bash /opt/zedair/setup-local.sh')
    if args.repair_mdns:
        repair_mdns(args.interface);return
    if args.interface:parser.error('--interface requires --repair-mdns')
    config=json.loads(Path('/etc/zedair/config.json').read_text())
    if config.get('tls_cert'):raise SystemExit('This helper is for HTTP installations. Keep your configured HTTPS endpoint and use the README manual DNS guidance.')
    host=config.get('host','0.0.0.0');port=config.get('port',8787)
    if host not in ('0.0.0.0','127.0.0.1','::','::1') or type(port) is not int or not 1024<=port<=65535:
        raise SystemExit('This helper expects the default local ZDL listener on an unprivileged port. See README.')
    host={'0.0.0.0':'127.0.0.1','::':'::1'}.get(host,host)
    binary=next((p for p in ('/usr/lib/systemd/systemd-socket-proxyd','/lib/systemd/systemd-socket-proxyd') if Path(p).exists()),None)
    if not binary:raise SystemExit('systemd-socket-proxyd is missing from this Ubuntu installation.')
    for name in units(binary,host,port):
        path=SYSTEMD/name
        if path.exists() and not path.read_text().startswith(LEGACY_MARKERS):raise SystemExit('Refusing to replace an unmanaged service: '+str(path))
    if (SYSTEMD/'zedair-local.socket').exists():
        subprocess.run(['systemctl','stop','zedair-local.socket','zedair-local.service'],check=False)
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
        try:probe.bind(('0.0.0.0',80))
        except OSError:raise SystemExit('Port 80 is already used by another service. Nothing was replaced; resolve the conflict first.')
    run('apt-get','update');run('apt-get','install','-y','avahi-daemon','avahi-utils','libnss-mdns')
    local={a['local'] for interface in json.loads(subprocess.check_output(['ip','-j','address'])) for a in interface.get('addr_info',[])}
    try:
        resolution=subprocess.run(['avahi-resolve-host-name','-4','zed.local'],capture_output=True,text=True,timeout=6)
        if resolution.returncode==0 and resolution.stdout.split()[-1] not in local:
            raise SystemExit('Another device already advertises zed.local. Resolve that name conflict first.')
    except subprocess.TimeoutExpired:pass
    original=AVAHI.read_text();backup=AVAHI.with_name('avahi-daemon.conf.zedair-before')
    if not backup.exists():shutil.copy2(AVAHI,backup)
    try:
        AVAHI.write_text(avahi_config(original))
        for name,content in units(binary,host,port).items():(SYSTEMD/name).write_text(content)
        run('systemctl','daemon-reload')
        run('systemctl','enable','--now','avahi-daemon','zedair-local.socket')
        run('systemctl','restart','avahi-daemon')
        run('systemctl','is-active','--quiet','zedair-local.socket','avahi-daemon')
    except Exception:
        AVAHI.write_text(original)
        subprocess.run(['systemctl','restart','avahi-daemon'],check=False)
        raise
    Path('/etc/zedair/local-address-enabled').write_text('http://zed.local\n')
    print('Open http://zed.local on your LAN. The old IP:port address still works.')
    print('No firewall or router rules were changed. See README if another device cannot resolve the name.')


if __name__=='__main__':
    try:main()
    except Exception as exc:raise SystemExit('Local-address setup stopped: '+str(exc))
