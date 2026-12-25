"""Cooperative storage scans. All paths remain inside the configured media root."""
import os
import queue
import time
from pathlib import Path
from storage_tools import (
    visible_files, stamp, duplicates, thumbnail_status, VIDEO, IMAGE,
    delete_batch, created_timestamp_map, resolve_created, format_dd_mon_yy,
)

THRESHOLDS=(100,200,300,400,500,1024)


def torrent_folder(desk,torrent):
    base=Path(torrent['downloadDir']).resolve()
    spec=desk.find_drive_for_path(base) if hasattr(desk,'find_drive_for_path') else None
    root=spec.root.resolve() if spec else desk.root.resolve()
    base.relative_to(root)
    parents=[]
    for item in torrent.get('files',[]):
        p=(base/item['name']).resolve()
        p.relative_to(base);p.relative_to(root)
        parents.append(p.parent)
    target=Path(os.path.commonpath(parents)) if parents else base
    # The common parent uses actual file paths, not the display name of a torrent.
    while target!=base and not target.is_dir():target=target.parent
    return target.relative_to(root).as_posix().removeprefix('./') if target!=root else ''


def scan(desk,job,mode,drive_filter=''):
    roots=desk.ready_roots(drive_filter) if hasattr(desk,'ready_roots') else [('primary','Primary Drive',desk.root)]
    if not roots:desk.destination('',reserve=False,drive=drive_filter)
    if mode=='duplicates':
        result=duplicates(desk,job,drive_filter=drive_filter) if hasattr(desk,'ready_roots') else duplicates(desk,job)
        rows=[{**f,'size':g['size'],'group':g['hash']} for g in result['groups'] for f in g['files']]
    else:
        rows=[];count=0
        dates_map=created_timestamp_map(desk)
        tz_name=desk.get_setting('timezone','Asia/Kolkata') if hasattr(desk,'get_setting') else 'UTC'
        for drive_id,drive_label,root in roots:
            for p in visible_files(root):
                desk.tasks.check(job);count+=1
                if count>100000:raise ValueError('Scan exceeds 100,000 files; narrow the media root')
                st=p.stat()
                if st.st_size>100*1024**2:
                    created=resolve_created(p,st,dates_map,root,drive_id=drive_id)
                    parent=p.parent.relative_to(root).as_posix()
                    rows.append({
                        'drive':drive_id,
                        'drive_label':drive_label,
                        'path':p.relative_to(root).as_posix(),
                        'name':p.name,
                        'folder':'' if parent=='.' else parent,
                        'size':st.st_size,
                        'stamp':f'{st.st_size}:{st.st_mtime_ns}',
                        'mtime':st.st_mtime,
                        'created':created,
                        'created_label':format_dd_mon_yy(created,tz_name),
                    })
                if count%100==0:job['detail']=f'Checked {count:,} files · {len(rows):,} large files';time.sleep(.005)
        result={'files':count}
    rows.sort(key=lambda f:(-f['size'],f.get('drive','primary'),f['path']))
    return {'entries':rows,'files':result['files'],'mode':mode,'scanned_at':time.time()}


def start(desk,mode,drive=''):
    if mode not in ('duplicates','large'):raise ValueError('Choose duplicates or large files')
    with desk.lock,desk.tasks.lock:
        for j in desk.tasks.jobs.values():
            if j['kind']=='cleaner-'+mode and j['status'] in ('queued','running'):return {'id':j['id']}
        queued=desk.tasks.submit('cleaner-'+mode,lambda job:scan(desk,job,mode,drive_filter=drive or ''))
        # Keep one result per tab; repeated whole-drive scans must not accumulate RAM.
        for key,j in list(desk.tasks.jobs.items()):
            if j['kind']=='cleaner-'+mode and j['status'] not in ('queued','running'):del desk.tasks.jobs[key]
        return queued


def result(desk,key,threshold=100,offset=0,sort='size',q=''):
    if threshold not in THRESHOLDS or offset<0:raise ValueError('Invalid Cleaner filter')
    if sort not in ('size','date','name'):raise ValueError('Invalid Cleaner sort')
    with desk.tasks.lock:
        job=desk.tasks.jobs.get(key)
        if not job or not job['kind'].startswith('cleaner-'):raise ValueError('Scan expired; scan again')
        status={k:job.get(k) for k in ('id','status','detail','bytes')}
        data=job.get('result')
    if not data:return status
    term=str(q or '').strip().casefold()
    active_rows=[r for r in data['entries'] if not r.get('deleted')]
    groups_total=0;recoverable_bytes=0;group_counts={}
    if data['mode']=='duplicates':
        grouped={}
        for r in active_rows:
            grouped.setdefault(r.get('group',''),[]).append(r)
        active_groups={g:files for g,files in grouped.items() if len(files)>1 and (not term or any(term in f['path'].casefold() for f in files))}
        groups_total=len(active_groups)
        recoverable_bytes=sum(files[0]['size']*(len(files)-1) for files in active_groups.values())
        if sort=='date':
            ordered_groups=sorted(active_groups.items(),key=lambda kv:(-max(f.get('created',f.get('mtime',0)) for f in kv[1]),kv[0]))
        elif sort=='name':
            ordered_groups=sorted(active_groups.items(),key=lambda kv:(min(f['path'].casefold() for f in kv[1]),kv[0]))
        else:
            ordered_groups=sorted(active_groups.items(),key=lambda kv:(-kv[1][0]['size'],kv[0]))
        rows=[]
        for ghash,files in ordered_groups:
            group_counts[ghash]=len(files)
            rows.extend(sorted(files,key=lambda f:(f.get('created',f.get('mtime',0)),f['path'].casefold())))
    else:
        rows=[r for r in active_rows if r['size']>threshold*1024**2 and (not term or term in r['path'].casefold())]
        recoverable_bytes=sum(r['size'] for r in rows)
        if sort=='date':
            rows.sort(key=lambda r:(-r.get('created',r.get('mtime',0)),-r['size'],r['path'].casefold()))
        elif sort=='name':
            rows.sort(key=lambda r:(r['path'].casefold(),-r['size']))
        else:
            rows.sort(key=lambda r:(-r['size'],r['path'].casefold()))
    tz_name=desk.get_setting('timezone','Asia/Kolkata') if hasattr(desk,'get_setting') else 'UTC'
    entries=[];pending=[]
    for row in rows[offset:offset+60]:
        item=dict(row)
        drive_id=item.get('drive') or 'primary'
        drive_root=desk.resolve_drive(drive_id).root if hasattr(desk,'resolve_drive') else desk.root
        p=drive_root/row['path'];suffix=p.suffix.lower()
        item.setdefault('drive',drive_id)
        item.setdefault('name',p.name)
        parent=p.parent.relative_to(drive_root).as_posix()
        item.setdefault('folder','' if parent=='.' else parent)
        created=item.get('created',item.get('mtime',0))
        item.setdefault('created',created)
        item.setdefault('created_label',format_dd_mon_yy(created,tz_name))
        if item.get('group') in group_counts:
            item['group_count']=group_counts[item['group']]
        item['preview']='image' if suffix in IMAGE else 'video' if suffix in VIDEO else ''
        try:
            item['thumbnail']=suffix in VIDEO and thumbnail_status(desk,p)=='ready'
            if suffix in VIDEO and thumbnail_status(desk,p)=='pending':pending.append(p)
        except OSError:item['thumbnail']=False
        entries.append(item)
    if pending:
        from storage_tools import queue_thumbnails
        queue_thumbnails(desk,pending[:20])
    return {
        **status,
        'mode':data['mode'],
        'previews_pending':bool(pending),
        'entries':entries,
        'total':len(rows),
        'groups_total':groups_total,
        'recoverable_bytes':recoverable_bytes,
        'offset':offset,
        'scanned_at':data['scanned_at'],
        'files':data['files'],
    }


def remove(desk,data,task=None):
    with desk.file_lock:
        job=desk.tasks.jobs.get(data.get('scan'))
        if not job or job['status']!='done' or not job['kind'].startswith('cleaner-'):raise ValueError('Complete a Cleaner scan first')
        rows=job['result']['entries'];selected=data.get('paths')
        if data.get('confirm') is not True or not isinstance(selected,list) or not 1<=len(selected)<=100 or len(set(selected))!=len(selected):raise ValueError('Confirm deleting 1–100 selected files')
        lookup={r['path']:r for r in rows if not r.get('deleted')}
        # Support optional 'drive::path' keys cleanly alongside plain path strings.
        by_key={(r.get('drive','primary')+'::'+r['path']):r for r in rows if not r.get('deleted')}
        def resolve_row(token):
            return by_key[token] if token in by_key else lookup[token]
        if any(token not in by_key and token not in lookup for token in selected):raise ValueError('Selection changed; refresh the scan')
        chosen_rows=[resolve_row(token) for token in selected]
        chosen_set={(r.get('drive','primary'),r['path']) for r in chosen_rows}
        if job['result']['mode']=='duplicates':
            from storage_tools import identical
            # Keep a currently unchanged, byte-identical copy for every selected file.
            for row in chosen_rows:
                name=row['path'];drive_id=row.get('drive','primary')
                keep=next((r for r in rows if not r.get('deleted') and r.get('group')==row['group'] and (r.get('drive','primary'),r['path']) not in chosen_set),None)
                if not keep:raise ValueError('Keep at least one copy in each duplicate group')
                a=desk.destination(name,reserve=False,drive=drive_id);b=desk.destination(keep['path'],reserve=False,drive=keep.get('drive','primary'))
                if task:task['detail']='Verifying '+name;desk.tasks.check(task)
                if stamp(a)!=row['stamp'] or stamp(b)!=keep['stamp'] or not identical(a,b,lambda:desk.tasks.check(task) if task else None) or stamp(b)!=keep['stamp']:raise ValueError('Duplicate files changed; scan again')
        if task:desk.tasks.check(task);task['detail']=f'Deleting {len(chosen_rows)} selected files'
        answer=delete_batch(desk,{'confirm':True,'files':[{'drive':r.get('drive','primary'),'path':r['path'],'stamp':r['stamp']} for r in chosen_rows]},task)
        for r in chosen_rows:r['deleted']=True
        return answer


def directory_sizes(desk,path):
    """Asynchronous recursive totals cached briefly; never traverse on an HTTP worker."""
    key=str(path)
    with desk.lock,desk.tasks.lock:
        cache=getattr(desk,'directory_size_cache',None)
        if cache is None:cache={};desk.directory_size_cache=cache
        old=cache.get(key)
        if old:
            task=desk.tasks.jobs.get(old['id'])
            if task and task['status'] in ('queued','running'):return {},True,''
            if task and task['status']=='error':return {},False,task['detail']
            if task and task['status']=='done' and time.time()-old['at']<120:return task['result'],False,''
        def work(job):
            totals={};count=0
            for p in visible_files(path):
                desk.tasks.check(job);count+=1
                if count>100000:raise ValueError('Folder scan exceeds 100,000 files')
                rel=p.relative_to(path)
                if len(rel.parts)>1:totals[rel.parts[0]]=totals.get(rel.parts[0],0)+p.stat().st_size
                if count%100==0:job['detail']=f'Checking folder sizes · {count:,} files';time.sleep(.005)
            return totals
        task=desk.tasks.submit('folder-sizes',work);cache[key]={'id':task['id'],'at':time.time()}
        if len(cache)>30:cache.pop(next(iter(cache)))
        return {},True,''
