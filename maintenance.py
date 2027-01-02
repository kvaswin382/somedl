"""Read-only dependency inventory and narrowly scoped maintenance actions."""
import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import time
import re
import threading
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

UPDATES={'yt-dlp','gallery-dl','playwright'}
LEGACY_STATE=Path('/var/lib/zedair-updates')
UPDATE_UNIT=Path('/etc/systemd/system/zedair-update@.service')
LEGACY_SCRIPT=Path('/opt/zedair/engine_update.py')
UPDATE_RULE=Path('/etc/polkit-1/rules.d/49-zedair-updates.rules')


_BIN_CACHE={}
_BIN_LOCK=threading.Lock()

def _tool_version(name,args):
    path=shutil.which(name)
    if not path:
        return {'name':name,'version':'Not installed','path':None}
    now_t=time.monotonic()
    key=(name,path)
    with _BIN_LOCK:
        cached=_BIN_CACHE.get(key)
        if cached and now_t-cached[0]<60.0:
            return {'name':name,'version':cached[1],'path':path}
    try:
        result=subprocess.run([path,*args],capture_output=True,text=True,timeout=3)
        version=((result.stdout or result.stderr).splitlines() or ['Unknown'])[0]
    except (OSError,subprocess.TimeoutExpired):
        version='Version check unavailable'
    with _BIN_LOCK:
        _BIN_CACHE[key]=(now_t,version)
    return {'name':name,'version':version,'path':path}

def inventory(desk,check=False):
    releases=check_releases(desk,force=check)
    packages=sorted([{'name':re.sub(r'[-_.]+','-',d.metadata.get('Name','unknown').lower()),'version':d.version} for d in importlib.metadata.distributions()],key=lambda d:d['name'].lower())
    for name in sorted(UPDATES):
        if not any(p['name'].lower()==name for p in packages):packages.append({'name':name,'version':'Not installed'})
    binaries=[_tool_version(name,args) for name,args in (('ffmpeg',['-version']),('rclone',['version']),('deno',['--version']),('transmission-daemon',['--version']))]
    for package in packages:
        current=releases.get('packages',{}).get(package['name'].lower(),{})
        package.update(current)
        package['has_update']=newer(current.get('latest_version'),package['version'])
        package['command']=engine_command(package['name']) if package['name'] in UPDATES and (package['has_update'] or package['version']=='Not installed') else ''
    managed={p['name']:p for p in packages if p['name'] in UPDATES}
    all_command=engine_command('all') if all(managed[n]['has_update'] for n in UPDATES) else ''
    return {'checking':releases.get('checking',False),'checked_at':releases.get('checked_at'),
            'python':sys.version.split()[0],'packages':packages,'system_tools':binaries,
            'all_command':all_command,'telegram':desk.get_setting('telegram_last_result',{})}


def engine_command(name):
    """Display-only, fixed allowlist. No subprocess or service operations."""
    if name not in UPDATES|{'all'}:raise ValueError('Unsupported engine')
    packages={'yt-dlp':"'yt-dlp[default]'",'gallery-dl':'gallery-dl','playwright':'playwright'}
    names=['yt-dlp','gallery-dl','playwright'] if name=='all' else [name]
    command='sudo /opt/zedair/venv/bin/python -m pip install --no-cache-dir --upgrade '+' '.join(packages[n] for n in names)
    if 'playwright' in names:command+=' &&\nsudo bash /opt/zedair/install-browser.sh --installed'
    return command



def newer(latest,installed):
    # Managed engines use numeric stable versions. Do not offer prereleases or
    # make an upgrade decision for an unknown/custom installed version.
    if not latest or not re.fullmatch(r'\d+(?:\.\d+)*',latest):return False
    if installed=='Not installed':return False
    if not re.fullmatch(r'\d+(?:\.\d+)*',installed):return False
    left=tuple(map(int,latest.split('.')));right=tuple(map(int,installed.split('.')))
    n=max(len(left),len(right))
    return left+(0,)*(n-len(left))>right+(0,)*(n-len(right))


SAFE_CACHE_NAMES=('.browser-error.jpg','.gallery-config.json','.engine-cookies.txt','.browser-cookies.txt')
PREVIEW_EXT={'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.webp':'image/webp','.ico':'image/x-icon'}
TEXT_EXT={'.json':'application/json; charset=utf-8','.txt':'text/plain; charset=utf-8','.log':'text/plain; charset=utf-8','.conf':'text/plain; charset=utf-8'}


def _safe_stage_name(stage):
    return bool(isinstance(stage,str) and stage and '/' not in stage and '\\' not in stage and stage not in ('.','..') and not stage.startswith('.'))


def _tz(desk):
    return desk.get_setting('timezone','Asia/Kolkata') if hasattr(desk,'get_setting') else 'UTC'


def _active_job_ids(desk):
    """Snapshot running worker/process IDs briefly under desk.lock."""
    with desk.lock:
        return set(desk.workers)|set(desk.processes)


def inspect_cache(desk):
    """Inventory safe caches, abandoned/partial download stages, and video thumbnails before cleanup."""
    from storage_tools import format_dd_mon_yy
    safe_cache=[];incomplete=[];thumb_count=0;thumb_bytes=0
    tz_name=_tz(desk)
    # Serialize cache tree scans under file_lock only so web requests never block on disk walks.
    with desk.file_lock:
        active=_active_job_ids(desk)
        roots=desk.ready_roots() if hasattr(desk,'ready_roots') else [('primary','Primary Drive',desk.root)]
        for drive_id,drive_label,drive_root in roots:
            root=drive_root/'.incomplete'
            if root.is_dir() and not root.is_symlink():
                for stage in sorted(root.iterdir(),key=lambda p:p.name):
                    if not stage.is_dir() or stage.is_symlink() or stage.name in active:continue
                    jobs=desk.rows('SELECT status,name,url FROM jobs WHERE id=?',(stage.name,))
                    job_status=jobs[0]['status'] if jobs else 'orphan'
                    job_name=(jobs[0]['name'] or jobs[0]['url']) if jobs else 'Orphaned staging directory'
                    if job_status in ('queued','running','retry','blocked','paused'):continue
                    files=[];total_bytes=0;safe_in_stage=0
                    for p in sorted(stage.rglob('*'),key=lambda item:item.as_posix()):
                        if not p.is_file() or p.is_symlink():continue
                        rel=p.relative_to(stage).as_posix()
                        st=p.stat();created=getattr(st,'st_birthtime',None) or st.st_mtime
                        suffix=p.suffix.lower()
                        preview_kind='image' if suffix in PREVIEW_EXT else 'text' if suffix in TEXT_EXT or p.name in SAFE_CACHE_NAMES else ''
                        if p.name in SAFE_CACHE_NAMES and '/' not in rel:
                            safe_cache.append({
                                'category':'stage-cache',
                                'label':p.name,
                                'drive':drive_id,
                                'drive_label':drive_label,
                                'stage':stage.name,
                                'relpath':rel,
                                'job_name':job_name,
                                'size':st.st_size,
                                'mtime':st.st_mtime,
                                'created':created,
                                'created_label':format_dd_mon_yy(created,tz_name),
                                'preview':preview_kind,
                            })
                            safe_in_stage+=1
                            continue
                        total_bytes+=st.st_size
                        if len(files)<40:
                            files.append({
                                'name':p.name,
                                'relpath':rel,
                                'size':st.st_size,
                                'mtime':st.st_mtime,
                                'created':created,
                                'created_label':format_dd_mon_yy(created,tz_name),
                                'preview':preview_kind,
                            })
                    if files or total_bytes>0 or safe_in_stage==0:
                        incomplete.append({
                            'drive':drive_id,
                            'drive_label':drive_label,
                            'stage':stage.name,
                            'job_status':job_status,
                            'job_name':job_name,
                            'total_bytes':total_bytes,
                            'file_count':len(files),
                            'files':files,
                            'abandoned':job_status in ('orphan','cancelled','done'),
                            'removable':job_status not in ('queued','running','retry','blocked','paused'),
                        })
            thumbs=drive_root/'.thumbnails'
            if thumbs.is_dir() and not thumbs.is_symlink():
                for p in thumbs.iterdir():
                    if p.is_file() and not p.is_symlink():
                        thumb_count+=1;thumb_bytes+=p.stat().st_size
        cache=desk.state/'favicon-cache'
        if cache.is_dir() and not cache.is_symlink():
            for p in sorted(cache.iterdir(),key=lambda item:item.name):
                if not p.is_file() or p.is_symlink():continue
                st=p.stat();created=getattr(st,'st_birthtime',None) or st.st_mtime
                safe_cache.append({
                    'category':'favicon',
                    'label':'Site favicon cache',
                    'drive':'',
                    'drive_label':'System',
                    'stage':'',
                    'relpath':p.name,
                    'job_name':p.name,
                    'size':st.st_size,
                    'mtime':st.st_mtime,
                    'created':created,
                    'created_label':format_dd_mon_yy(created,tz_name),
                    'preview':'image' if st.st_size>0 else '',
                })
    safe_bytes=sum(i['size'] for i in safe_cache)
    incomplete_bytes=sum(i['total_bytes'] for i in incomplete)
    return {
        'safe_cache':safe_cache[:120],
        'safe_count':len(safe_cache),
        'safe_bytes':safe_bytes,
        'incomplete':incomplete[:80],
        'incomplete_count':len(incomplete),
        'incomplete_bytes':incomplete_bytes,
        'thumbnails':{'count':thumb_count,'bytes':thumb_bytes},
    }


def preview_cache_file(desk,scope,relpath,stage='',drive=''):
    """Read a bounded safe cache/staging file for in-UI preview before deletion."""
    if not isinstance(relpath,str) or not relpath or relpath.startswith(('/','\\')) or '..' in Path(relpath).parts:
        raise ValueError('Invalid cache file path')
    with desk.file_lock:
        if scope=='favicon':
            root=(desk.state/'favicon-cache').resolve()
            if '/' in relpath or '\\' in relpath:raise ValueError('Invalid favicon file')
            target=(root/relpath).resolve()
        elif scope=='incomplete':
            if not _safe_stage_name(stage):raise ValueError('Invalid staging folder')
            drive_root=desk.resolve_drive(drive).root if hasattr(desk,'resolve_drive') else desk.root
            root=(drive_root/'.incomplete'/stage).resolve()
            target=(root/relpath).resolve()
        else:
            raise ValueError('Invalid cache preview scope')
        if not target.is_relative_to(root) or target.is_symlink() or not target.is_file():
            raise ValueError('Cache file not found')
        suffix=target.suffix.lower()
        size=target.stat().st_size
        if suffix in PREVIEW_EXT or target.name=='.browser-error.jpg':
            if size>8*1024*1024:raise ValueError('Preview image exceeds 8 MiB limit')
            raw=target.read_bytes()
            if scope=='favicon' and not (raw.startswith(b'\x00\x00\x01\x00') or raw.startswith(b'\x89PNG') or raw.startswith(b'\xff\xd8')):
                return b'Empty negative-cache placeholder (0 bytes)' if not raw else b'Cached non-image entry', 'text/plain; charset=utf-8', target.name
            mime=PREVIEW_EXT.get(suffix,'image/jpeg')
            return raw,mime,target.name
        if suffix in TEXT_EXT or target.name in SAFE_CACHE_NAMES:
            raw=target.read_bytes()[:262144]
            mime=TEXT_EXT.get(suffix,'text/plain; charset=utf-8')
            return raw,mime,target.name
        raise ValueError('Binary partial media files cannot be previewed safely before completion.')


def fetch_releases():
    result={}
    for package in sorted(UPDATES):
        try:
            request=urllib.request.Request('https://pypi.org/pypi/'+package+'/json',headers={'User-Agent':'ZDL release checker'})
            with urllib.request.urlopen(request,timeout=4) as response:raw=response.read(4*1024*1024+1)
            if len(raw)>4*1024*1024:raise ValueError('Release metadata too large')
            value=json.loads(raw)['info']['version']
            if not isinstance(value,str) or not re.fullmatch(r'\d+(?:\.\d+)*',value):raise ValueError('No stable release metadata')
            result[package]={'latest_version':value}
        except Exception:result[package]={'check_error':True}
    return result


def check_releases(desk,force=False):
    """Lazy asynchronous check, cached one hour; never block the UI on PyPI."""
    with desk.lock:
        if not hasattr(desk,'release_cache'):
            try:desk.release_cache=json.loads((desk.state/'engine-releases.json').read_text())
            except (OSError,ValueError):desk.release_cache={}
            desk.release_checking=False
        age=time.time()-desk.release_cache.get('checked_at',0)
        if not desk.release_checking and (age>3600 or (force and age>30)) and not desk.stop.is_set():
            desk.release_checking=True
            def work():
                result={'checked_at':time.time(),'packages':fetch_releases()}
                with desk.lock:
                    desk.release_cache=result;desk.release_checking=False
                    if not desk.stop.is_set():
                        try:
                            temp=desk.state/'engine-releases.tmp';temp.write_text(json.dumps(result));temp.chmod(0o600)
                            os.replace(temp,desk.state/'engine-releases.json')
                        except OSError:pass
            threading.Thread(target=work,daemon=True).start()
        return {**desk.release_cache,'checking':desk.release_checking}


def clear_cache(desk,data):
    removed=0;freed=0
    requested_stages=data.get('stages') if data.get('confirm') is True and isinstance(data.get('stages'),list) else []
    selected_stages={s for s in requested_stages if _safe_stage_name(s)}
    with desk.file_lock:
        active=_active_job_ids(desk)
        roots=desk.ready_roots() if hasattr(desk,'ready_roots') else [('primary','Primary Drive',desk.root)]
        for _,_,drive_root in roots:
            root=drive_root/'.incomplete'
            if root.is_dir() and not root.is_symlink():
                for stage in root.iterdir():
                    if not stage.is_dir() or stage.is_symlink() or stage.name in active:continue
                    jobs=desk.rows('SELECT status FROM jobs WHERE id=?',(stage.name,))
                    job_status=jobs[0]['status'] if jobs else 'orphan'
                    # Partial files and archives are never ordinary cache unless explicitly selected.
                    remove_abandoned=data.get('remove_abandoned') is True and data.get('confirm') is True and (not jobs or job_status=='cancelled')
                    remove_selected=stage.name in selected_stages and job_status not in ('queued','running','retry','blocked','paused')
                    if remove_abandoned or remove_selected:
                        for p in stage.rglob('*'):
                            if p.is_file() and not p.is_symlink():freed+=p.stat().st_size
                        shutil.rmtree(stage);removed+=1;continue
                    if jobs and job_status in ('queued','running','retry','blocked','paused'):continue
                    for name in SAFE_CACHE_NAMES:
                        p=stage/name
                        if p.is_file() and not p.is_symlink():freed+=p.stat().st_size;p.unlink();removed+=1
            if data.get('clear_thumbnails') is True and data.get('confirm') is True:
                thumbs=drive_root/'.thumbnails'
                if thumbs.is_dir() and not thumbs.is_symlink():
                    for p in thumbs.iterdir():
                        if p.is_file() and not p.is_symlink():freed+=p.stat().st_size;p.unlink();removed+=1
        cache=desk.state/'favicon-cache'
        if cache.is_dir() and not cache.is_symlink():
            for p in cache.iterdir():
                if p.is_file() and not p.is_symlink():freed+=p.stat().st_size;p.unlink();removed+=1
    if removed and hasattr(desk,'db'):
        from activities import record
        record(desk,'cache cleared',f'{removed} items · {freed} bytes freed')
    return {'removed':removed,'bytes':freed,'message':'Cleared selected cache items. Active downloads and preserved media remain safe.'}


_FAVICON_GUARD = threading.Lock()
_FAVICON_INFLIGHT = {}

def favicon(desk,jid):
    import download_http as http
    job=desk.job(jid);p=urlsplit(job['url']);origin=p.scheme+'://'+p.netloc
    root=desk.state/'favicon-cache';root.mkdir(mode=0o700,exist_ok=True)
    key=hashlib.sha256(origin.encode()).hexdigest();path=root/key
    if path.is_file() and time.time()-path.stat().st_mtime<86400:return path.read_bytes(),'image/x-icon'
    with _FAVICON_GUARD:
        origin_lock=_FAVICON_INFLIGHT.get(key)
        if origin_lock is None:
            origin_lock=threading.Lock()
            _FAVICON_INFLIGHT[key]=origin_lock
            if len(_FAVICON_INFLIGHT)>512:
                _FAVICON_INFLIGHT.clear()
                _FAVICON_INFLIGHT[key]=origin_lock
    with origin_lock:
        if path.is_file() and time.time()-path.stat().st_mtime<86400:return path.read_bytes(),'image/x-icon'
        try:
            with http.request(http.opener(),origin+'/favicon.ico',timeout=2.5) as response:
                body=response.read(65537)
                if len(body)>65536 or not (body.startswith(b'\x00\x00\x01\x00') or body.startswith(b'\x89PNG') or body.startswith(b'\xff\xd8')):raise ValueError('Not a raster icon')
            temp=path.with_suffix('.tmp');temp.write_bytes(body);os.replace(temp,path)
            return body,'image/x-icon'
        except Exception:
            # Negative cache avoids repeatedly fetching absent favicons on queue redraw.
            path.write_bytes(b'');return b'','image/x-icon'


def retire_update_service():
    """Root installer only: revoke access and mask the retired GUI updater."""
    if os.geteuid()!=0:raise ValueError('Root is required to remove updater integration')
    UPDATE_RULE.unlink(missing_ok=True)
    # Mask and reload before inspecting active instances: polkit rule reload is
    # asynchronous, so revoking its file alone leaves a short activation window.
    UPDATE_UNIT.unlink(missing_ok=True)
    UPDATE_UNIT.symlink_to('/dev/null')
    subprocess.run(['/usr/bin/systemctl','daemon-reload'],check=True,timeout=30)
    # Never interrupt pip mid-install. An active legacy operation requires attention
    # before deployment; removing the permission already prevents new web requests.
    for name in sorted(UPDATES):
        result=subprocess.run(['/usr/bin/systemctl','is-active','zedair-update@'+name+'.service'],capture_output=True,text=True,timeout=10)
        state=result.stdout.strip()
        if state not in ('inactive','failed','unknown'):
            raise ValueError('Legacy engine updater may still be running ('+name+'). Inspect sudo systemctl status zedair-update@'+name+'.service before retrying; no package operation was interrupted.')
    LEGACY_SCRIPT.unlink(missing_ok=True)
    (LEGACY_STATE/'integration.json').unlink(missing_ok=True)
