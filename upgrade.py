#!/usr/bin/env python3
"""Install a checked-out source revision without touching External Storage or fstab."""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

BASE=Path(__file__).resolve().parent
APP=Path('/opt/zedair')
STATE=Path('/var/lib/zedair')
CONFIG=Path('/etc/zedair')
BACKUPS=Path('/var/backups/zedair')
FILES=('instagram_browser.py','instagram_fallback.py','instagram_rapidapi.py','rapidapi_config.py','remote_serve.py','remote_ftp.py','app_time.py','gallery_meter.py','torrent_add.py','activities.py','job_logs.py','storage_tools.py','storage_drives.py','drive_control.py','folder_rules.py','remotes.py','remote_download.py','schedules.py','backups.py','system_control.py','reddit_media.py','url_input.py','download_http.py','engine_settings.py','web_session.py','notifications.py','health_alerts.py','browser_capture.py','download_engine.py','instagram_story.py','maintenance.py','server.py','media.py','platforms.py','publishing.py','speedcheck.py','systemstats.py', 'profiles.py', 'facebook_profile.py', 'instagram_profile.py', 'browser_video.py', 'page_media.py', 'fileops.py','torrent_ownership.py','worker_activity.py','instagram_policy.py','ytdlp_plugins.py','cleaner.py', 'reels.py', 'vpn.py', 'vpn_control.py', 'setup-local.py', 'setup-local.sh', 'install-facebook.sh', 'install-browser.sh','install-speedtest.py','install-speedtest.sh','manage-drives.sh','README.md','MIGRATION.md','AGENT.md','LICENSE','requirements.txt','update.sh','upgrade.sh','upgrade.py')

def run(*args):
    subprocess.run([str(x) for x in args],check=True)

LOCAL_SOCKET_ACTIVE=None

def stop():
    global LOCAL_SOCKET_ACTIVE
    if LOCAL_SOCKET_ACTIVE is None:
        LOCAL_SOCKET_ACTIVE=subprocess.run(['systemctl','is-active','--quiet','zedair-local.socket'],check=False).returncode==0
    if LOCAL_SOCKET_ACTIVE:run('systemctl','stop','zedair-local.socket','zedair-local.service')
    run('systemctl','stop','zedair','zedair-transmission')

def start():
    # Web UI still starts if External Storage is absent and Transmission cannot start.
    subprocess.run(['systemctl','start','zedair-transmission'],check=False)
    run('systemctl','start','zedair')
    if LOCAL_SOCKET_ACTIVE:run('systemctl','start','zedair-local.socket')

def backup():
    stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    destination=BACKUPS/stamp
    destination.mkdir(parents=True,mode=0o700)
    (destination/'app').mkdir()
    for name in (*FILES, 'batches.py'):
        if (APP/name).exists():run('cp','-a',APP/name,destination/'app'/name)
    run('cp','-a',APP/'static',destination/'app'/'static')
    run('cp','-a',STATE,destination/'state')
    run('cp','-a',CONFIG,destination/'config')
    (destination/'backup.json').write_text(json.dumps({'format':1,'created':stamp}))
    print('Backup saved: '+str(destination),flush=True)
    return destination

def validate_backup(destination):
    # Backups are private, root-owned directories created by this updater.
    destination=destination.resolve()
    if destination.parent!=BACKUPS.resolve() or destination.is_symlink() or destination.stat().st_uid!=0:
        raise ValueError('Use a root-owned backup directly under /var/backups/zedair')
    if json.loads((destination/'backup.json').read_text()).get('format')!=1:
        raise ValueError('Unsupported backup format')
    return destination

def restore(destination):
    destination=validate_backup(destination)
    for name in FILES:
        (APP/name).unlink(missing_ok=True)
    shutil.rmtree(APP/'static')
    run('cp','-a',str(destination/'app')+'/.',APP)
    # Remove current state only after backup validation. Caller saves a fresh backup first.
    shutil.rmtree(STATE)
    shutil.rmtree(CONFIG)
    run('cp','-a',destination/'state',STATE)
    run('cp','-a',destination/'config',CONFIG)

def healthy():
    config=json.loads((CONFIG/'config.json').read_text())
    # A TLS-configured host may use a private CA. Check systemd instead of bypassing TLS checks.
    if config.get('tls_cert'):
        time.sleep(2)
        run('systemctl','is-active','--quiet','zedair')
        return
    host=config.get('host','0.0.0.0')
    if host in ('0.0.0.0','::'):host='127.0.0.1'
    url=f"http://{host}:{config.get('port',8787)}/api/auth"
    for _ in range(15):
        try:
            with urllib.request.urlopen(url,timeout=2) as response:
                if 'authenticated' in json.load(response):return
        except (OSError,ValueError):pass
        time.sleep(1)
    raise RuntimeError('Updated web app did not pass its local health check')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rollback',type=Path,help='Restore an updater backup, saving the current installation first')
    args=parser.parse_args()
    if os.geteuid()!=0:raise SystemExit('Run: sudo bash upgrade.sh')
    if not (CONFIG/'config.json').is_file() or not (APP/'venv/bin/python').exists():
        raise SystemExit('No existing installation found. Use sudo bash install.sh for first installation.')
    config=json.loads((CONFIG/'config.json').read_text())
    if Path(config['state'])!=STATE:
        raise SystemExit('Custom state path detected. This updater supports the installer defaults only.')
    if not args.rollback:
        if BASE==APP:raise SystemExit('Run upgrade.sh from your Git checkout or extracted new package, not /opt/zedair.')
        for name in FILES:
            if not (BASE/name).is_file():raise SystemExit('Missing package file: '+name)
        with tempfile.TemporaryDirectory() as temp:
            for name in ('instagram_fallback.py','instagram_rapidapi.py','rapidapi_config.py','remote_serve.py','remote_ftp.py','app_time.py','gallery_meter.py','torrent_add.py','activities.py','job_logs.py','storage_tools.py','storage_drives.py','drive_control.py','folder_rules.py','remotes.py','remote_download.py','schedules.py','backups.py','system_control.py','reddit_media.py','url_input.py','download_http.py','engine_settings.py','web_session.py','notifications.py','health_alerts.py','browser_capture.py','download_engine.py','instagram_story.py','maintenance.py','server.py','media.py','platforms.py','publishing.py','speedcheck.py','systemstats.py','profiles.py','facebook_profile.py', 'instagram_profile.py', 'browser_video.py', 'page_media.py', 'fileops.py','torrent_ownership.py','worker_activity.py','instagram_policy.py','ytdlp_plugins.py','cleaner.py','reels.py','vpn.py','vpn_control.py','setup-local.py','install-speedtest.py','upgrade.py'):
                import py_compile
                py_compile.compile(str(BASE/name),cfile=str(Path(temp)/(name+'c')),doraise=True)
        run(APP/'venv/bin/python','-c','import yt_dlp, gallery_dl')
        # Install only the new archive dependency; do not change download engines.
        run(APP/'venv/bin/python','-c',"import importlib.util,subprocess,sys; subprocess.run([sys.executable,'-m','pip','install','--disable-pip-version-check','py7zr==1.0.0'],check=True) if importlib.util.find_spec('py7zr') is None else None")
    elif not (args.rollback/'backup.json').is_file():
        raise SystemExit('Backup not found')
    required=sum(p.stat().st_size for p in STATE.rglob('*') if p.is_file())+256*1024**2
    if shutil.disk_usage('/var').free<required:
        raise SystemExit('Not enough internal disk space for a safe backup. Free space before updating.')
    os.umask(0o077)
    BACKUPS.mkdir(parents=True,exist_ok=True,mode=0o700)
    if APP==Path('/opt/zedair'):
        from maintenance import retire_update_service
        retire_update_service()
    stop()
    saved=None
    try:
        saved=backup()
        if args.rollback:
            restore(args.rollback)
        else:
            (APP/'batches.py').unlink(missing_ok=True)
            for name in FILES:
                shutil.copyfile(BASE/name,APP/name)
                (APP/name).chmod(0o644)
            shutil.rmtree(APP/'static')
            shutil.copytree(BASE/'static',APP/'static')
            for item in (APP/'static').rglob('*'):
                item.chmod(0o755 if item.is_dir() else 0o644)
            (APP/'static').chmod(0o755)
        if APP==Path('/opt/zedair'):
            from system_control import install as install_system_control
            install_system_control()
            run('apt-get','install','-y','rclone','wireguard-tools','openvpn')
            if not args.rollback:
                from remotes import import_login_config
                import_login_config(STATE)
        start()
        healthy()
    except Exception:
        if saved:
            stop()
            restore(saved)
            start()
            print('Update failed. Previous application and private state restored.',file=sys.stderr)
        else:
            start()
        raise
    print('ZDL update complete. Refresh the browser (Ctrl+F5).')
    print('External Storage files, mount configuration and Python engine versions were not changed.')
    print('Keep the backup until you have checked the app. Backups contain private login cookies.')

if __name__=='__main__':
    try:main()
    except Exception as exc:raise SystemExit('Upgrade stopped: '+str(exc))
