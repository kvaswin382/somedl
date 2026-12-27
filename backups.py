"""Stream TAR/GZIP or stage password-protected 7z; retain only app-owned backups."""
import contextlib
import shutil
import io
import json
import os
import secrets
import sqlite3
import subprocess
import tarfile
import threading
import time
from pathlib import Path
from activities import record
from remotes import relative


def backup(desk,job,options):
    name=options['remote'];root=relative(options.get('path',''));scope=options['scope']
    archive_format=options.get('archive_format','tar')
    password=options.get('password','')
    if options.get('password_saved') and not password:
        password=(desk.state/'backup-password').read_text()
    if archive_format not in ('tar','tar.gz','7z'):raise ValueError('Unsupported backup archive format')
    if password and archive_format!='7z':raise ValueError('Archive passwords require 7z; use an encrypted remote for TAR')
    job.update(phase='Preparing',bytes=0,archived_files=0)
    staging=None;archive=None
    if archive_format=='7z':
        import py7zr
        import storage_drives
        picked=storage_drives.select_write_drive(desk)
        staging=picked['drive'].root/'.incomplete'/('backup-'+job['id'])
        archive=staging/'backup.7z'
    appid=desk.get_setting('backup_app_id')
    if not appid:appid=secrets.token_hex(16);desk.set_setting('backup_app_id',appid)
    import datetime
    from app_time import zone
    target='/'.join(p for p in (root,'zedair-'+appid,datetime.datetime.now(zone(desk)).strftime('%Y%m%dT%H%M%S%z')+'-'+job['id']+'.'+archive_format) if p)
    remote=desk.remotes
    args=remote.stream_args(name,target) if archive_format!='7z' else None
    snapshot=desk.state/('.backup-'+job['id']+'.sqlite3')
    sink=None;done=threading.Event();errors=[];success=False;monitor=None;sent=0
    try:
        desk.tasks.check(job)
        if staging:staging.mkdir(mode=0o700,parents=True,exist_ok=False)
        if scope in ('system','both'):
            with desk.lock,sqlite3.connect(snapshot) as conn:desk.db.backup(conn)
            snapshot.chmod(0o600)
        if scope in ('ssd','both','selected'):desk.destination('',reserve=False)
        elif scope=='all_drives':
            if not (desk.ready_roots() if hasattr(desk,'ready_roots') else [1]):desk.destination('',reserve=False)
        def start_upload(args,total=None):
            nonlocal sink,monitor
            desk.tasks.check(job)
            job.update(phase='Uploading',detail='Uploading archive',speed=0)
            job.pop('progress',None)
            if total:job.update(total_bytes=total,progress=0)
            sink=desk.tasks.process(job,args,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            def log():
                for line in sink.stderr:
                    try:
                        entry=json.loads(line);stats=entry.get('stats',{})
                        if 'bytes' in stats:
                            transferred=max(0,int(stats['bytes']))
                            delta=max(0,transferred-job['bytes'])
                            desk.record_direction('rclone:'+name,0,delta)
                            job.update(bytes=transferred,speed=max(0,stats.get('speed') or 0))
                            if total:job['progress']=min(99,100*transferred/total)
                        if entry.get('level')=='error':errors.append(str(entry.get('msg','')));del errors[:-5]
                    except (ValueError,TypeError):pass
            monitor=threading.Thread(target=log,daemon=True);monitor.start()
        if args:start_upload(args)
        def watch():
            while not done.wait(.5):
                if desk.stop.is_set() or job['cancel'].is_set():
                    if sink and sink.poll() is None:sink.terminate()
                    return
        watcher=threading.Thread(target=watch,daemon=True);watcher.start()
        class Writer:
            def write(self,block):
                nonlocal sent
                desk.tasks.check(job);n=sink.stdin.write(block);sent+=n;return n
        def add(tar,path,arc):
            desk.tasks.check(job)
            if path.is_symlink() or not path.is_file():return
            before=path.stat();info=tar.gettarinfo(str(path),arcname=arc)
            with path.open('rb') as src:tar.addfile(info,src)
            after=path.stat()
            if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise ValueError('File changed during backup: '+arc+'; retry while idle')
            job['archived_files']+=1
            job['detail']=('Compressing ' if archive else 'Uploading ')+arc
        @contextlib.contextmanager
        def open_archive():
            if archive_format!='7z':
                kwargs={'compresslevel':options.get('compression_level',1)} if archive_format=='tar.gz' else {}
                with tarfile.open(fileobj=Writer(),mode='w|gz' if archive_format=='tar.gz' else 'w|',bufsize=64*1024,**kwargs) as tar:
                    yield tar
            else:
                job.update(phase='Compressing',detail='Creating 7z archive on external storage')
                last_check=[0.]
                class CheckedReader(io.BufferedReader):
                    def read(self,size=-1):
                        desk.tasks.check(job)
                        if time.monotonic()-last_check[0]>1:
                            last_check[0]=time.monotonic()
                            if shutil.disk_usage(staging).free<max(64*1024*1024,float(desk.get_setting('reserve_gib',1))*1024**3):raise ValueError('External storage is full; backup stopped')
                        return super().read(size)
                with py7zr.SevenZipFile(archive,'w',password=password or None,header_encryption=bool(password),
                                       filters=[{'id':py7zr.FILTER_LZMA2,'preset':options.get('compression_level',1)}]) as seven:
                    class Adapter:
                        def gettarinfo(self,path,arcname):
                            info=tarfile.TarInfo(arcname);info.size=Path(path).stat().st_size;return info
                        def addfile(self,info,src):
                            # Stream each source directly into the seekable 7z archive; no temporary TAR.
                            if isinstance(src,io.BytesIO):seven.writef(src,info.name)
                            else:
                                with CheckedReader(io.FileIO(src.name,'r')) as checked:seven.writef(checked,info.name)
                    yield Adapter()
        with open_archive() as tar:
            manifest=json.dumps({'app':'zedair','format':1,'owner':appid,'scope':scope,'created':time.time(),'timezone':desk.get_setting('timezone','Asia/Kolkata')}).encode()
            info=tarfile.TarInfo('zedair-backup.json');info.size=len(manifest);info.mode=0o600;tar.addfile(info,io.BytesIO(manifest))
            if scope in ('system','both'):
                add(tar,snapshot,'system/state/desk.sqlite3')
                app=Path(__file__).resolve().parent
                for p in sorted(app.iterdir()):
                    if p.is_file() and p.suffix in ('.py','.sh','.md','.txt'):add(tar,p,'system/app/'+p.name)
                for p in (app/'static').rglob('*'):add(tar,p,'system/app/static/'+str(p.relative_to(app/'static')))
                # Private state only; exclude live databases, engine work specs,
                # diagnostics and ephemeral caches. Cookies retain their names.
                for p in desk.state.rglob('*'):
                    rel=p.relative_to(desk.state)
                    if p==snapshot or p.name.startswith('.') or any(x in ('favicon-cache','transmission','engine-releases.json') for x in rel.parts):continue
                    if p.name in ('desk.sqlite3','desk.sqlite3-wal','desk.sqlite3-shm') or p.name.startswith(('video-','profile-','gallery-')):continue
                    if p.suffix in ('.txt','.json','.conf') or p.name=='backup-password' or 'cookies' in rel.parts or 'vpn' in rel.parts:add(tar,p,'system/state/'+rel.as_posix())
                config=json.dumps(desk.config).encode();info=tarfile.TarInfo('system/config.json');info.size=len(config);info.mode=0o600;tar.addfile(info,io.BytesIO(config))
            if scope in ('ssd','both','selected','all_drives'):
                from storage_tools import visible_files
                if scope=='all_drives':
                    targets=[]
                    for d_id,_,d_root in (desk.ready_roots() if hasattr(desk,'ready_roots') else [('primary','Primary Drive',desk.root)]):
                        arc_prefix='ssd' if d_id=='primary' else 'drives/'+d_id
                        for p in visible_files(d_root):
                            desk.destination(p.relative_to(d_root).as_posix(),reserve=False,drive=d_id)
                            add(tar,p,arc_prefix+'/'+p.relative_to(d_root).as_posix())
                else:
                    roots=[desk.destination(item,reserve=False) for item in options.get('selected',[])] if scope=='selected' else [desk.root]
                    included=[]
                    for selected_root in sorted(set(roots),key=lambda p:len(p.parts)):
                        if any(selected_root.is_relative_to(parent) for parent in included):continue
                        included.append(selected_root)
                        for p in ([selected_root] if selected_root.is_file() else visible_files(selected_root)):
                            desk.destination(p.relative_to(desk.root).as_posix(),reserve=False)
                            add(tar,p,'ssd/'+p.relative_to(desk.root).as_posix())
        if archive:
            total=archive.stat().st_size
            start_upload(remote.stream_args(name,target,size=total),total)
            with archive.open('rb') as src:
                while block:=src.read(256*1024):
                    desk.tasks.check(job);sent+=sink.stdin.write(block)
        sink.stdin.close()
        try:desk.tasks.wait(job,sink)
        except ValueError:
            from notifications import sanitized
            raise ValueError(sanitized('; '.join(errors)) or 'Backup upload failed') from None
        if monitor:monitor.join(timeout=3)
        desk.record_direction('rclone:'+name,0,max(0,sent-job['bytes']))
        job['bytes']=max(sent,job['bytes'])
        success=True;job.update(progress=100,phase='Completed',speed=0)
        desk.write('INSERT INTO backups(remote,path,created,owner) VALUES(?,?,?,?)',(name,target,time.time(),appid))
        cutoff=time.time()-int(options['days'])*86400
        # Only paths recorded after this application's successful uploads. No
        # recursive purge, filename guessing, or deletion of other remotes' data.
        for row in desk.rows('SELECT * FROM backups WHERE owner=? AND remote=? AND created<?',(appid,name,cutoff)):
            desk.tasks.check(job)
            prefix='/'.join(p for p in (root,'zedair-'+appid) if p)+'/'
            if not row['path'].startswith(prefix) or '/' in row['path'][len(prefix):]:continue
            remote.run('deletefile',remote.target(name,row['path']),json_output=False)
            desk.write('DELETE FROM backups WHERE remote=? AND path=?',(name,row['path']))
            record(desk,'backup expired',name+':'+row['path'])
        if hasattr(desk,'notices'):
            from notifications import format_backup_alert
            try:desk.notices.put_nowait((format_backup_alert(True,remote=name,path=target,scope=scope,archive_format=archive_format,bytes_sent=job['bytes']),None))
            except Exception:pass
        return {'remote':name,'path':target,'bytes':job['bytes']}
    except Exception as exc:
        if not isinstance(exc,InterruptedError) and hasattr(desk,'critical_notices'):
            from notifications import format_backup_alert
            try:desk.critical_notices.put_nowait((format_backup_alert(False,remote=name,path=target,error=str(exc)),None))
            except Exception:pass
        raise
    finally:
        done.set()
        if sink and sink.poll() is None:
            sink.terminate()
            try:sink.wait(timeout=15)
            except subprocess.TimeoutExpired:sink.kill();sink.wait()
        if sink:
            if sink.stdin and not sink.stdin.closed:
                try:sink.stdin.close()
                except OSError:pass
            if monitor:monitor.join(timeout=2)
            if sink.stderr:sink.stderr.close()
        snapshot.unlink(missing_ok=True)
        if staging:shutil.rmtree(staging,ignore_errors=True)
        if sink and not success:
            try:remote.run('deletefile',remote.target(name,target),json_output=False)
            except Exception as exc:record(desk,'backup cleanup failed',name+':'+target+' '+str(exc))
