"""Crash-resumable, numbered publication on filesystems without hard links (exFAT)."""
import hashlib
import json
import os
import re
import time
from pathlib import Path

MEDIA = {'.mp4','.mkv','.webm','.mov','.avi','.m4v','.mp3','.m4a','.ogg','.opus','.flac','.wav','.aac','.jpg','.jpeg','.png','.webp','.gif','.avif','.srt','.vtt','.ass','.ts','.m4b'}

def filename(title, suffix=''):
    """Sanitize and bound filenames to <=110 UTF-8 bytes while preserving collection suffixes."""
    clean_suffix = re.sub(r'[\x00-\x1f<>:"/\\|?*]', '_', str(suffix or ''))
    clean_suffix = re.sub(r'\s+', ' ', clean_suffix).rstrip(' .')
    suffix_bytes = len(clean_suffix.encode('utf-8'))
    max_base_bytes = max(1, 110 - suffix_bytes) if clean_suffix else 110
    title = re.sub(r'[\x00-\x1f<>:"/\\|?*]', '_', str(title))
    title = re.sub(r'\s+', ' ', title).strip(' .')
    title = title.encode()[:max_base_bytes].decode('utf-8', 'ignore').rstrip(' .') or 'Download'
    result = title + clean_suffix
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', result, re.I):
        result = '_' + result
    return result

def fingerprint(path):
    size = path.stat().st_size
    with path.open('rb') as stream:
        first = stream.read(65536)
        stream.seek(max(0,size-65536))
        last = stream.read(65536)
    return hashlib.sha256(str(size).encode()+first+last).hexdigest()

def facebook_title(data, fallback='Facebook'):
    """Use only metadata exposed for this post; never invent a creator/caption."""
    creator=data.get('uploader') or data.get('creator') or data.get('channel') or data.get('author')
    if isinstance(creator,dict):creator=creator.get('name')
    if not isinstance(creator,str):creator=''
    caption=data.get('description') or data.get('title') or ''
    if not isinstance(caption,str):caption=''
    caption=re.sub(r'\s*[|–-]\s*Facebook\s*$','',caption,flags=re.I).strip()
    if caption.lower() in ('facebook','log in or sign up','watch'):caption=''
    creator=creator.strip()
    value=(creator+' - '+caption) if creator and caption and creator!=caption else creator or caption
    return filename(value or (fallback+' - '+str(data.get('id','video'))))


def title_for(path,platform=''):
    for meta in (path.with_suffix('.info.json'),path.with_suffix('.json'),Path(str(path)+'.json')):
        if meta.is_file() and meta.stat().st_size < 16*1024*1024:
            try:
                data=json.loads(meta.read_text())
                if platform=='facebook' or str(data.get('extractor','')).lower().startswith('facebook'):
                    return facebook_title(data)
                value=data.get('title') or data.get('description')
                if value:
                    return filename(value)
            except (ValueError,OSError):
                pass
    return filename(re.sub(r' \[[^\]]+\]$', '', path.stem))

def publish(desk, job, stage, destination):
    with desk.file_lock:
        return _publish(desk, job, stage, destination)

def _publish(desk, job, stage, destination):
    jid=job['id']
    # Journal commits precede rename. A restart in the publish phase never re-downloads.
    for row in desk.rows('SELECT * FROM published WHERE job=? AND complete=0',(jid,)):
        finish(desk,row,stage,destination)
    registered=json.loads((stage/'.outputs.json').read_text()) if (stage/'.outputs.json').exists() else []
    candidates=sorted(p for p in stage.iterdir() if p.is_file() and not p.is_symlink() and not p.name.startswith('.') and (p.suffix.lower() in MEDIA or p.name in registered))
    occupied={p.name.casefold() for p in destination.iterdir()}
    drive_spec=desk.find_drive_for_path(destination) if hasattr(desk,'find_drive_for_path') else None
    drive_id=drive_spec.id if drive_spec else 'primary'
    drive_root=drive_spec.root if drive_spec else desk.root
    for source in candidates:
        if desk.rows('SELECT source FROM published WHERE job=? AND source=?',(jid,source.name)):
            continue
        desk.destination(str(destination.relative_to(drive_root)),reserve=False,drive=drive_id)
        custom=job.get('filename','')
        import platforms
        stem=filename(Path(custom).stem if Path(custom).suffix.lower() in MEDIA or Path(custom).suffix.lower()==source.suffix.lower() else custom) if custom else title_for(source,platforms.platform_for(job.get('url','')))
        marker=('ZEDAIR-RESERVED:'+jid+':'+source.name).encode()
        for index in range(100000):
            target=destination/(stem+(f' ({index})' if index else '')+source.suffix.lower())
            # Explicit casefold also protects Windows use when tests run on case-sensitive Linux.
            if target.name.casefold() in occupied:
                continue
            try:
                with target.open('xb') as out:
                    out.write(marker); out.flush(); os.fsync(out.fileno())
                occupied.add(target.name.casefold())
                break
            except FileExistsError:
                continue
        else:
            raise ValueError('Too many files with the same title')
        desk.write('INSERT INTO published(job,source,target,signature,complete) VALUES (?,?,?,?,0)',
                   (jid,source.name,target.name,fingerprint(source)))
        finish(desk,{'job':jid,'source':source.name,'target':target.name,'signature':fingerprint(source)},stage,destination)
    saved=desk.rows('SELECT target FROM published WHERE job=? AND complete=1',(jid,))
    if saved and not all((destination/r['target']).is_file() and not (destination/r['target']).is_symlink() and (destination/r['target']).stat().st_size>0 for r in saved):
        raise ValueError('Previously published files are missing from the destination. Retry as a fresh download.')
    if not saved:
        raise ValueError('No downloadable media files were produced. Check the link and website cookies.')

def finish(desk,row,stage,destination):
    source=stage/row['source']; target=destination/row['target']
    drive_spec=desk.find_drive_for_path(destination) if hasattr(desk,'find_drive_for_path') else None
    drive_id=drive_spec.id if drive_spec else 'primary'
    drive_root=drive_spec.root if drive_spec else desk.root
    desk.destination(str(destination.relative_to(drive_root)),reserve=False,drive=drive_id)
    if source.exists():
        marker=('ZEDAIR-RESERVED:'+row['job']+':'+row['source']).encode()
        if target.is_symlink() or not target.is_file() or target.stat().st_size!=len(marker) or target.read_bytes()!=marker:
            raise ValueError('A reserved output file changed; publication stopped to preserve it')
        os.replace(source,target)
    elif not target.is_file() or target.is_symlink() or fingerprint(target)!=row['signature']:
        raise ValueError('A published output file is missing or changed; inspect storage before retrying')
    # Persist completion time separately from the source website's original mtime.
    stat=target.stat();folder=destination.relative_to(drive_root).as_posix()
    if folder=='.':folder=''
    downloaded_ts=time.time()
    with desk.lock:
        desk.db.execute('INSERT INTO file_dates(drive,folder,name,size,mtime_ns,downloaded) VALUES(?,?,?,?,?,?) ON CONFLICT(drive,folder,name) DO UPDATE SET size=excluded.size,mtime_ns=excluded.mtime_ns,downloaded=excluded.downloaded',
                        (drive_id,folder,target.name,stat.st_size,stat.st_mtime_ns,downloaded_ts))
        desk.db.execute('UPDATE published SET complete=1 WHERE job=? AND source=?',(row['job'],row['source']))
        desk.db.commit()
    import reels as reels_mod
    reels_mod.upsert_file(desk, target, downloaded_ts=downloaded_ts, drive=drive_id)
