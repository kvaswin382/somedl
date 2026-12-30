"""Confined, bounded-memory file operations with no overwrite on exFAT."""
import os
import secrets
import shutil
from pathlib import Path
from publishing import filename, MEDIA
from torrent_ownership import paths as torrent_paths, overlaps


def _drive_of(desk, path):
    if hasattr(desk, 'find_drive_for_path'):
        spec = desk.find_drive_for_path(path)
        if spec:
            return spec.id, spec.root
    return 'primary', desk.root


def finish_folder_rename(desk):
    """Complete metadata after an interrupted atomic directory rename."""
    import json
    journal=desk.state/'folder-rename.json'
    if not journal.exists():return
    data=json.loads(journal.read_text())
    old=data['source'];new=data['target'];drive_id=data.get('drive') or 'primary'
    source=desk.destination(old,reserve=False,drive=drive_id);target=desk.destination(new,reserve=False,drive=drive_id)
    if source.exists():
        if target.exists():raise ValueError('Folder rename recovery conflict; both names exist')
        journal.unlink();return
    if not target.is_dir():raise ValueError('Folder rename recovery requires the original External Storage folder')
    if [target.stat().st_dev,target.stat().st_ino]!=data['identity']:
        if not data.get('content_stamp') or folder_inventory(desk,target)['content_stamp']!=data['content_stamp']:
            raise ValueError('Folder changed during rename recovery; inspect the External Storage folder')
    with desk.lock:
        try:
            for table in ('file_dates','covers'):
                for row in desk.rows('SELECT DISTINCT folder FROM '+table+' WHERE drive=?',(drive_id,)):
                    folder=row['folder']
                    if folder==old or folder.startswith(old+'/'):
                        desk.db.execute('UPDATE OR REPLACE '+table+' SET folder=? WHERE drive=? AND folder=?',(new+folder[len(old):],drive_id,folder))
            for row in desk.rows('SELECT id,folder,subdir,drive,resolved_drive FROM jobs'):
                jdrive=row['resolved_drive'] or row['drive'] or 'primary'
                if jdrive!=drive_id:continue
                path='/'.join(p for p in (row['folder'],row['subdir']) if p)
                if path==old or path.startswith(old+'/'):
                    desk.db.execute("UPDATE jobs SET folder=?,subdir='' WHERE id=?",(new+path[len(old):],row['id']))
            desk.db.commit()
        except Exception:desk.db.rollback();raise
    journal.unlink()
    import reels as reels_mod
    reels_mod.rename_folder_prefix(desk, old, new, drive=drive_id)


def rename_folder(desk,data):
    import json
    from server import safe_relative
    from activities import record
    with desk.file_lock,desk.lock,desk.tasks.lock:
        finish_folder_rename(desk)
        drive_req=data.get('drive') or ''
        old=safe_relative(data.get('path',''));name=safe_relative(data.get('name',''))
        if not old or not name or '/' in name:raise ValueError('Choose a folder and one valid new name')
        source=desk.destination(old,reserve=False,drive=drive_req)
        drive_id,drive_root=_drive_of(desk,source)
        if not source.is_dir():raise ValueError('Folder not found')
        from storage_tools import stamp
        if data.get('stamp')!=stamp(source):raise ValueError('Folder changed; refresh and try again')
        if source.name==name:return {'path':old,'drive':drive_id}
        target=source.with_name(name)
        if any(p.name.casefold()==name.casefold() for p in source.parent.iterdir()):raise ValueError('A file or folder already uses that name')
        if any(j['status'] in ('queued','running') for j in desk.tasks.jobs.values()):raise ValueError('Wait for background storage/backup work to finish before renaming a folder')
        if any(u['folder'].is_relative_to(source) for u in desk.tasks.uploads.values()):raise ValueError('Finish uploads into this folder first')
        for job in desk.rows("SELECT * FROM jobs WHERE status IN ('queued','running','paused','blocked','retry')"):
            jdrive=job['resolved_drive'] or job['drive'] or 'primary'
            if jdrive==drive_id and (drive_root/job['folder']/job['subdir']).is_relative_to(source):raise ValueError('A queued download uses this folder; cancel or finish it first')
        for jid in set(desk.workers)|set(desk.processes):
            job=desk.job(jid)
            jdrive=job.get('resolved_drive') or job.get('drive') or 'primary'
            if jdrive==drive_id and (drive_root/job['folder']/job['subdir']).is_relative_to(source):raise ValueError('Wait for this folder’s download worker to stop')
        if overlaps(source,protection(desk)['torrents']):raise ValueError('Remove the torrent using this folder first; keep its files')
        inventory=folder_inventory(desk,source)  # Refuse symlinks, nested mounts and special files.
        new=target.relative_to(drive_root).as_posix();st=source.stat()
        journal=desk.state/'folder-rename.json';temp=journal.with_suffix('.tmp')
        with temp.open('w') as stream:
            json.dump({'drive':drive_id,'source':old,'target':new,'identity':[st.st_dev,st.st_ino],'content_stamp':inventory['content_stamp']},stream);stream.flush();os.fsync(stream.fileno())
        temp.chmod(0o600);os.replace(temp,journal)
        try:os.rename(source,target)
        except OSError:journal.unlink(missing_ok=True);raise
        finish_folder_rename(desk)
        record(desk,'folder renamed',f'[{drive_id}] {old} → {new}' if drive_id!='primary' else old+' → '+new)
        return {'path':new,'drive':drive_id}


def protection(desk):
    """One ownership snapshot per batch, with persisted torrent protection offline."""
    torrents=torrent_paths(desk)
    legacy=[]
    for j in desk.rows("SELECT id,folder,subdir,layout,drive,resolved_drive FROM jobs WHERE status IN ('running','queued','retry','paused','blocked')"):
        if j['layout']==1:
            r=desk.resolve_drive(j.get('resolved_drive') or j.get('drive') or '').root if hasattr(desk,'resolve_drive') else desk.root
            legacy.append(r/j['folder']/j['subdir'])
    reserved=set()
    for r in desk.rows('SELECT p.target,j.folder,j.subdir,j.drive,j.resolved_drive FROM published p JOIN jobs j ON p.job=j.id WHERE p.complete=0'):
        root=desk.resolve_drive(r.get('resolved_drive') or r.get('drive') or '').root if hasattr(desk,'resolve_drive') else desk.root
        reserved.add(root/r['folder']/r['subdir']/r['target'])
    return {
        'legacy':legacy,
        'reserved':reserved,
        'torrents':torrents
    }


def check_file(path,stamp=None):
    if not path.is_file() or path.is_symlink():raise ValueError('Select a regular downloaded file')
    st=path.stat()
    if stamp!=f'{st.st_size}:{st.st_mtime_ns}':raise ValueError('File changed. Refresh the file list first.')
    return st


def guard(desk,path,stamp=None,ownership=None):
    st=check_file(path,stamp)
    ownership=protection(desk) if ownership is None else ownership
    for folder in ownership['legacy']:
        if path.is_relative_to(folder):
            raise ValueError('Cancel the legacy download before changing its files')
    if path in ownership['reserved']:raise ValueError('This file is still being saved')
    if overlaps(path,ownership['torrents']):raise ValueError('Remove this torrent from its queue before changing its files')
    return st


def target_name(value,source):
    if not isinstance(value,str) or not value.strip() or len(value.encode())>150 or any(c in value for c in '/\\'):
        raise ValueError('Enter a short filename without a folder path')
    value=value.strip()
    stem=Path(value).stem if Path(value).suffix.lower() in MEDIA or Path(value).suffix.lower()==source.suffix.lower() else value
    return filename(stem)+source.suffix


def manage(desk,data,ownership=None):
    action=data.get('action')
    if action not in ('rename','copy','move'):raise ValueError('Choose rename, copy or move')
    with desk.file_lock:
        src_drive_req=data.get('drive') or ''
        source=desk.destination(data.get('path',''),reserve=False,drive=src_drive_req)
        src_drive,src_root=_drive_of(desk,source)
        st=guard(desk,source,data.get('stamp'),ownership=ownership)
        dst_drive_req=src_drive if action=='rename' else (data.get('target_drive') or src_drive)
        folder=source.parent if action=='rename' else desk.destination(data.get('folder',''),reserve=False,drive=dst_drive_req)
        dst_drive,dst_root=_drive_of(desk,folder)
        if not folder.is_dir():raise ValueError('Choose an existing destination folder')
        name=target_name(data.get('name'),source) if action=='rename' else source.name
        if source==folder/name:raise ValueError('Choose a different name or destination')
        cross_drive=src_drive!=dst_drive
        oldfolder=source.parent.relative_to(src_root).as_posix();oldfolder='' if oldfolder=='.' else oldfolder
        olddate=desk.rows('SELECT * FROM file_dates WHERE drive=? AND folder=? AND name=?',(src_drive,oldfolder,source.name))
        taken={p.name.casefold() for p in folder.iterdir()}
        base=Path(name)
        for i in range(100000):
            target=folder/(base.stem+(f' ({i})' if i else '')+base.suffix)
            if target.name.casefold() not in taken:break
        else:raise ValueError('Too many duplicate filenames')
        temporary=folder/('.zedair-copy-'+secrets.token_hex(12))
        reserved=False
        try:
            if action=='copy' or cross_drive:
                dst_st=desk.storage(drive=dst_drive)
                if dst_st['free']-st.st_size<dst_st.get('reserve_gib',desk.get_setting('reserve_gib',5))*1024**3:
                    raise ValueError('Not enough External Storage space for this transfer and the free-space reserve')
                with source.open('rb') as src,temporary.open('xb') as dst:
                    shutil.copyfileobj(src,dst,1024*1024);dst.flush();os.fsync(dst.fileno())
                after=source.stat()
                if (after.st_size,after.st_mtime_ns)!=(st.st_size,st.st_mtime_ns):raise ValueError('Source changed during copy; please retry')
                shutil.copystat(source,temporary)
            desk.destination('' if folder==dst_root else folder.relative_to(dst_root).as_posix(),reserve=False,drive=dst_drive)
            # Publication uses the same file lock. Never overwrite an existing target.
            marker=('ZEDAIR-FILEOP:'+secrets.token_hex(12)).encode()
            with target.open('xb') as stream:stream.write(marker)
            reserved=True
            if target.is_symlink() or target.read_bytes()!=marker:raise ValueError('Destination changed during operation')
            use_stream_src=(action=='copy' or cross_drive)
            os.replace(temporary if use_stream_src else source,target);reserved=False
            if action=='move' and cross_drive:
                source.unlink()
            tf=folder.relative_to(dst_root).as_posix();tf='' if tf=='.' else tf
            stat=target.stat()
            date=olddate[0]['downloaded'] if olddate and olddate[0]['size']==st.st_size and olddate[0]['mtime_ns']==st.st_mtime_ns else st.st_mtime
            with desk.lock:
                desk.db.execute('INSERT OR REPLACE INTO file_dates(drive,folder,name,size,mtime_ns,downloaded) VALUES(?,?,?,?,?,?)',(dst_drive,tf,target.name,stat.st_size,stat.st_mtime_ns,date))
                if action!='copy':desk.db.execute('DELETE FROM file_dates WHERE drive=? AND folder=? AND name=?',(src_drive,oldfolder,source.name))
                desk.db.commit()
            import reels as reels_mod
            reels_mod.upsert_file(desk, target, downloaded_ts=date, drive=dst_drive)
            if action!='copy':
                reels_mod.remove_path(desk, f'{oldfolder}/{source.name}' if oldfolder else source.name, drive=src_drive)
            return {'path':target.relative_to(dst_root).as_posix(),'drive':dst_drive}
        finally:
            temporary.unlink(missing_ok=True)
            if reserved and target.is_file() and not target.is_symlink() and target.stat().st_size==len(marker) and target.read_bytes()==marker:target.unlink()


def manage_batch(desk,data):
    items=data.get('files');action=data.get('action')
    if action not in ('copy','move') or not isinstance(items,list) or not 1<=len(items)<=100:
        raise ValueError('Select 1–100 files to copy or move')
    if any(not isinstance(i,dict) for i in items):raise ValueError('Invalid file selection')
    if len({(i.get('drive') or data.get('drive') or 'primary',i.get('path')) for i in items})!=len(items):raise ValueError('Select each file only once')
    with desk.file_lock:
        dst_drive_req=data.get('target_drive') or data.get('drive') or ''
        folder=desk.destination(data.get('folder',''),reserve=False,drive=dst_drive_req)
        dst_drive,_=_drive_of(desk,folder)
        if not folder.is_dir():raise ValueError('Choose an existing destination')
        copy_total=0
        ownership=protection(desk)
        for item in items:
            src_drive_req=item.get('drive') or data.get('drive') or ''
            source=desk.destination(item.get('path',''),reserve=False,drive=src_drive_req)
            sz=guard(desk,source,item.get('stamp'),ownership=ownership).st_size
            src_drive,_=_drive_of(desk,source)
            if action=='copy' or src_drive!=dst_drive:copy_total+=sz
            if source.parent==folder:raise ValueError('Choose a different destination folder')
        dst_st=desk.storage(drive=dst_drive)
        if copy_total>0 and dst_st['free']-copy_total<dst_st.get('reserve_gib',desk.get_setting('reserve_gib',5))*1024**3:
            raise ValueError('Not enough External Storage space for all selected files and the free-space reserve')
        results=[]
        for item in items:
            src_drive_req=item.get('drive') or data.get('drive') or ''
            try:results.append({'source':item['path'],**manage(desk,{**item,'action':action,'drive':src_drive_req,'target_drive':dst_drive,'folder':data.get('folder','')},ownership=ownership)})
            except Exception as exc:
                return {'results':results,'error':str(exc),'failed':item['path'],'remaining':len(items)-len(results)}
        return {'results':results,'remaining':0}


def folder_inventory(desk,path,drive_root=None):
    import hashlib
    root=drive_root or desk.root
    if path==root or not path.is_dir() or path.is_symlink():raise ValueError('Select a subfolder inside External Storage')
    fingerprint=hashlib.sha256();files=0;size=0
    for current,dirs,names in os.walk(path,followlinks=False):
        for name in sorted(dirs+names):
            child=Path(current)/name
            if child.is_symlink() or os.path.ismount(child):raise ValueError('Folder contains a symlink or nested mount; remove it separately')
            st=child.stat()
            fingerprint.update((child.relative_to(path).as_posix()+f'\0{st.st_mode}:{st.st_size}:{st.st_mtime_ns}\n').encode())
            if child.is_file():files+=1;size+=st.st_size
            elif not child.is_dir():raise ValueError('Folder contains a special file')
    durable=fingerprint.hexdigest()
    st=path.stat();fingerprint.update(f'{st.st_dev}:{st.st_ino}:{st.st_mtime_ns}'.encode())
    return {'files':files,'bytes':size,'stamp':fingerprint.hexdigest(),'content_stamp':durable}


def inspect_folder(desk,data):
    with desk.file_lock:
        drive_req=data.get('drive') or ''
        path=desk.destination(data.get('path',''),reserve=False,drive=drive_req)
        _,drive_root=_drive_of(desk,path)
        return folder_inventory(desk,path,drive_root=drive_root)


def delete_folder(desk,data):
    if data.get('confirm') is not True:raise ValueError('Confirm permanently deleting the folder and its contents')
    with desk.file_lock:
        drive_req=data.get('drive') or ''
        path=desk.destination(data.get('path',''),reserve=False,drive=drive_req)
        drive_id,drive_root=_drive_of(desk,path)
        inventory=folder_inventory(desk,path,drive_root=drive_root)
        if data.get('stamp')!=inventory['stamp']:raise ValueError('Folder changed. Review its contents and confirm deletion again.')
        for j in desk.rows("SELECT id,folder,subdir,layout,drive,resolved_drive FROM jobs WHERE status IN ('running','queued','retry','paused','blocked')"):
            jdrive=j.get('resolved_drive') or j.get('drive') or 'primary'
            if jdrive==drive_id and (drive_root/j['folder']/j['subdir']).is_relative_to(path):raise ValueError('A queued download uses this folder. Remove or cancel it first.')
        running=set(desk.workers)|set(desk.processes)|({desk.current} if desk.current else set())
        if running:
            active=[desk.job(jid) for jid in running]
            if any((a.get('resolved_drive') or a.get('drive') or 'primary')==drive_id and (drive_root/a['folder']/a['subdir']).is_relative_to(path) for a in active):raise ValueError('Wait for the current download to stop')
        for r in desk.rows('SELECT p.target,j.folder,j.subdir,j.drive,j.resolved_drive FROM published p JOIN jobs j ON p.job=j.id WHERE p.complete=0'):
            jdrive=r.get('resolved_drive') or r.get('drive') or 'primary'
            if jdrive==drive_id and (drive_root/r['folder']/r['subdir']/r['target']).is_relative_to(path):raise ValueError('A file in this folder is still being saved')
        if overlaps(path,torrent_paths(desk)):raise ValueError('Remove the torrent using this folder before deleting its files')
        desk.destination(data['path'],reserve=False,drive=drive_id)
        shutil.rmtree(path)  # Python's fd-based implementation does not follow substituted symlinks.
        relative=path.relative_to(drive_root).as_posix()
        with desk.lock:
            for row in desk.rows('SELECT DISTINCT folder FROM file_dates WHERE drive=?',(drive_id,)):
                if row['folder']==relative or row['folder'].startswith(relative+'/'):
                    desk.db.execute('DELETE FROM file_dates WHERE drive=? AND folder=?',(drive_id,row['folder']))
            desk.db.commit()
        import reels as reels_mod
        reels_mod.remove_folder_prefix(desk, relative, drive=drive_id)
